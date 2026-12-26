"""Exercise workstation library configuration and restart through the web entry points."""

from pathlib import Path

import pytest

from cad_dxf_agent.core.document_store import GCSDocumentStore, InMemoryDocumentStore
from cad_dxf_agent.core.local_document_store import LocalDocumentStore


def test_store_selection(tmp_path, monkeypatch):
    from web.backend import main

    monkeypatch.setattr(main, "_document_store", None)
    monkeypatch.setenv("CAD_WEB_DEV_MODE", "1")
    monkeypatch.delenv("CAD_LOCAL_LIBRARY_DIR", raising=False)
    assert isinstance(main._get_document_store(), InMemoryDocumentStore)
    monkeypatch.setattr(main, "_document_store", None)
    monkeypatch.setenv("CAD_LOCAL_LIBRARY_DIR", str(tmp_path / "library"))
    assert isinstance(main._get_document_store(), LocalDocumentStore)
    monkeypatch.setattr(main, "_document_store", None)
    monkeypatch.delenv("CAD_WEB_DEV_MODE", raising=False)
    assert isinstance(main._get_document_store(), GCSDocumentStore)


def test_restart_restores_last_approved_dxf(client, sample_dxf, tmp_path, monkeypatch):
    import ezdxf
    from web.backend import main

    monkeypatch.setattr(main, "_document_store", None)
    monkeypatch.setenv("CAD_WEB_DEV_MODE", "1")
    monkeypatch.setenv("CAD_LOCAL_LIBRARY_DIR", str(tmp_path / "library"))
    document = ezdxf.readfile(sample_dxf)
    document.units = 4
    document.layers.add("REFERENCE-ONLY")
    document.save()
    source = sample_dxf.read_bytes()
    handle = ezdxf.readfile(sample_dxf).modelspace().query("LINE").first.dxf.handle
    record = client.post("/api/documents", files={"file": ("plan.dxf", source)}).json()["document"]
    route = f"/api/documents/{record['doc_id']}"

    def preview(session_id, role):
        response = client.get("/api/render", params={"session_id": session_id, "type": role})
        response.raise_for_status()
        assert response.content.startswith(b"\x89PNG")
        return response.content

    scratch = client.post("/api/upload", files={"file": ("plan.dxf", source)}).json()
    original_png = preview(scratch["session_id"], "original")
    loaded = client.post(route + "/load").json()
    info = loaded["file_info"]
    assert original_png == preview(loaded["session_id"], "original")
    assert scratch["file_info"] == info
    assert info["drawing_units"] == "millimeters"
    assert "REFERENCE-ONLY" in info["layers"]
    assert info["layer_count"] == len(info["layers"])
    sid = {"session_id": loaded["session_id"]}
    prompt = "Move selected by (12, 0)"
    client.post(
        "/api/v2/prompt",
        json={**sid, "prompt": prompt, "selected_regions": [{"handles": [handle]}]},
    ).raise_for_status()
    plan = client.post("/api/v2/preview", json=sid).json()["data"]["plan_id"]
    client.post(
        "/api/v2/approve", json={**sid, "plan_id": plan, "approved": True}
    ).raise_for_status()
    result = client.post("/api/v2/apply", json={**sid, "plan_id": plan}).json()["data"]
    assert result["status"] == "success" and not result["warnings"]
    active_info = result["file_info"]
    assert active_info["filename"] == info["filename"]
    assert active_info["entity_count"] == info["entity_count"] + 1
    assert set(active_info["layers"]) == {*info["layers"], "AI_REV_NOTES"}
    assert client.post(route + "/load").json()["file_info"] == active_info
    resume = client.post("/api/session/reconnect", json={"document_id": record["doc_id"]})
    assert resume.json()["file_info"] == active_info
    assert client.post("/api/undo", json=sid).json()["file_info"] == info
    assert client.post("/api/redo", json=sid).json()["file_info"] == active_info
    before = client.get("/api/download", params=sid).content
    edited_png = preview(sid["session_id"], "edited")
    assert edited_png != original_png
    main.session_mgr.delete(sid["session_id"])
    monkeypatch.setattr(main, "_document_store", None)
    reopened = client.post(route + "/load").json()
    assert reopened["restored"] and reopened["has_edited"]
    store = main._get_document_store()
    assert store.get_work_progress(record["user_id"], record["doc_id"]).last_prompt == prompt
    edited_info = reopened["file_info"]
    assert edited_info == active_info
    assert edited_info["drawing_units"] == "millimeters"
    assert set(edited_info["layers"]) == {*info["layers"], "AI_REV_NOTES"}
    assert edited_info["layer_count"] == len(edited_info["layers"])
    assert edited_info["entity_count"] == info["entity_count"] + 1
    main.session_mgr.delete(reopened["session_id"])
    reconnected = client.post(
        "/api/session/reconnect", json={"document_id": record["doc_id"]}
    ).json()
    assert reconnected["file_info"] == edited_info
    current = {"session_id": reconnected["session_id"]}
    assert preview(current["session_id"], "original") == original_png
    assert preview(current["session_id"], "edited") == edited_png
    assert client.get("/api/dxf", params={**current, "type": "original"}).content == source
    assert client.get("/api/download", params=current).content == before
    out = tmp_path / "reopened.dxf"
    out.write_bytes(before)
    assert ezdxf.readfile(out).entitydb[handle].dxf.start.x == 12

    def disk_full(*args):
        raise OSError("disk full")

    monkeypatch.setattr(store, "save_work_progress", disk_full)
    assert client.post(route + "/save-progress").status_code == 503
    client.post(
        "/api/v2/prompt",
        json={
            **current,
            "prompt": "Move selected by (1, 0)",
            "selected_regions": [{"handles": [handle]}],
        },
    ).raise_for_status()
    next_plan = client.post("/api/v2/preview", json=current).json()["data"]["plan_id"]
    client.post(
        "/api/v2/approve", json={**current, "plan_id": next_plan, "approved": True}
    ).raise_for_status()
    failure = client.post("/api/v2/apply", json={**current, "plan_id": next_plan}).json()["data"]
    assert failure["status"] == "success"
    assert any("Library save failed" in warning for warning in failure["warnings"])
    assert store.get_working_dxf(record["user_id"], record["doc_id"]) == before
    out.write_bytes(client.get("/api/download", params=current).content)
    assert ezdxf.readfile(out).entitydb[handle].dxf.start.x == 13
    assert client.post("/api/undo", json=current).json()["library_saved"] is False
    assert client.post("/api/redo", json=current).json()["library_saved"] is False


def test_library_upload_bounds_read_at_file_quota(client, monkeypatch, tmp_path):
    from starlette.datastructures import UploadFile
    from web.backend import main

    from cad_dxf_agent.core import document_store

    monkeypatch.setattr(main, "_document_store", LocalDocumentStore(tmp_path))
    monkeypatch.setattr(document_store, "MAX_FILE_SIZE_BYTES", 64)
    original_read = UploadFile.read
    sizes = []

    async def read(file, size=-1):
        sizes.append(size)
        return await original_read(file, size)

    monkeypatch.setattr(UploadFile, "read", read)
    response = client.post("/api/documents", files={"file": ("large.dxf", b"0" * 1024)})
    assert sizes == [65]
    assert response.status_code == 413
    assert response.json()["detail"]["max_file_size_bytes"] == 64
    assert client.get("/api/documents").json()["documents"] == []


def test_cancelled_save_finishes_before_the_next_revision(tmp_path, monkeypatch):
    import asyncio
    from threading import Event

    from web.backend import main

    store = LocalDocumentStore(tmp_path / "library")
    record = store.save_document("one", "source.dxf", b"original")
    monkeypatch.setattr(main, "_document_store", store)
    session = main.session_mgr.create("one")
    session.document_id = record.doc_id
    entered, release = Event(), Event()
    original_save = store.save_work_progress

    def slow_save(user, doc_id, progress, path):
        if progress.last_prompt == "first":
            entered.set()
            assert release.wait(5)
        original_save(user, doc_id, progress, path)

    monkeypatch.setattr(store, "save_work_progress", slow_save)

    async def run():
        session.conversation_history = [{"role": "user", "text": "first"}]
        old = asyncio.create_task(main._save_work_progress(session, "one"))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            old.cancel()
            session.conversation_history = [{"role": "user", "text": "second"}]
            new = asyncio.create_task(main._save_work_progress(session, "one"))
            await asyncio.sleep(0)
            assert not old.done() and not new.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await old
        assert await new
        assert store.get_work_progress("one", record.doc_id).last_prompt == "second"

    asyncio.run(run())


@pytest.mark.parametrize("route", ["load", "reconnect"])
def test_failed_library_open_preserves_other_session_and_can_retry(
    client, auth_user, sample_dxf_bytes, tmp_path, monkeypatch, route
):
    import sqlite3
    from contextlib import closing

    import ezdxf
    from web.backend import main

    from cad_dxf_agent.models.work_progress_schema import WorkProgress

    store = LocalDocumentStore(tmp_path / "library")
    monkeypatch.setattr(main, "_document_store", store)
    uid = auth_user["uid"]
    healthy = store.save_document(uid, "open.dxf", sample_dxf_bytes)
    active = client.post(f"/api/documents/{healthy.doc_id}/load").json()["session_id"]

    def open_document(doc):
        if route == "reconnect":
            return client.post("/api/session/reconnect", json={"document_id": doc.doc_id})
        return client.post(f"/api/documents/{doc.doc_id}/load")

    bad = store.save_document(uid, "truncated.dxf", b"truncated drawing")
    for _ in range(2):
        response = open_document(bad)
        assert response.status_code == 422 and "original DXF" in response.json()["detail"]
    assert store.get_file_data(uid, bad.doc_id) == b"truncated drawing"
    assert store.get_document(uid, bad.doc_id).last_accessed == bad.last_accessed
    doc = store.save_document(uid, "saved.dxf", sample_dxf_bytes)
    progress = WorkProgress(user_id=uid, doc_id=doc.doc_id, has_working_dxf=True)
    edited = tmp_path / "edited.dxf"

    drawing = ezdxf.new(units=4)
    drawing.modelspace().add_line((12, 0), (22, 0))
    drawing.saveas(edited)
    store.save_work_progress(uid, doc.doc_id, progress, edited)
    for working, status in [(None, 503), (b"incomplete revision", 422)]:
        with closing(sqlite3.connect(store.path)) as db, db:
            db.execute("UPDATE documents SET working=? WHERE doc_id=?", (working, doc.doc_id))
        response = open_document(doc)
        assert response.status_code == status and "working DXF" in response.json()["detail"]
        assert store.get_work_snapshot(uid, doc.doc_id) == (progress, working)
        assert store.get_document(uid, doc.doc_id).last_accessed == doc.last_accessed
        assert client.post(f"/api/documents/{doc.doc_id}/save-progress").status_code == 404
        sessions = client.get("/api/sessions/active").json()["sessions"]
        assert [s["session_id"] for s in sessions] == [active]
        assert client.get("/api/dxf", params={"session_id": active}).content == sample_dxf_bytes

    store.save_work_progress(uid, doc.doc_id, progress, edited)
    opened = open_document(doc).json()
    assert opened["restored"] and opened["has_edited"]
    sid = {"session_id": opened["session_id"]}
    assert open_document(doc).json()["session_id"] == sid["session_id"]
    assert client.get("/api/download", params=sid).content == edited.read_bytes()
    assert client.get("/api/dxf", params={**sid, "type": "original"}).content == sample_dxf_bytes


@pytest.mark.parametrize(
    "name", ["metadata.json", "original.dxf", "work_progress.json", "working.dxf"]
)
def test_hosted_library_read_error_returns_retryable_status(
    client, auth_user, sample_dxf_bytes, monkeypatch, name
):
    from unittest.mock import Mock

    from web.backend import main

    from cad_dxf_agent.models.document_schema import UserDocument
    from cad_dxf_agent.models.work_progress_schema import WorkProgress

    uid = auth_user["uid"]
    doc = UserDocument(user_id=uid, filename="hosted.dxf", file_size_bytes=len(sample_dxf_bytes))
    progress = WorkProgress(user_id=uid, doc_id=doc.doc_id, has_working_dxf=True)
    blobs = {}
    for key, payload in [
        ("metadata.json", doc.model_dump_json()),
        ("original.dxf", sample_dxf_bytes),
        ("work_progress.json", progress.model_dump_json()),
        ("working.dxf", sample_dxf_bytes),
    ]:
        blob = Mock()
        blob.exists.return_value = True
        blob.generation = 1
        blob.metadata = {}
        download = blob.download_as_text if isinstance(payload, str) else blob.download_as_bytes
        download.return_value = payload
        if key == name:
            download.side_effect = OSError("temporary storage failure")
        blobs[key] = blob
    bucket = Mock()
    bucket.blob.side_effect = lambda path: blobs[path.rsplit("/", 1)[1]]
    bucket.get_blob.side_effect = bucket.blob.side_effect
    store = GCSDocumentStore()
    monkeypatch.setattr(store, "_bucket", lambda: bucket)
    monkeypatch.setattr(main, "_document_store", store)
    response = client.post("/api/session/reconnect", json={"document_id": doc.doc_id})
    assert response.status_code == 503
    assert client.get("/api/sessions/active").json()["sessions"] == []
    for blob in blobs.values():
        blob.upload_from_string.assert_not_called()


def test_clear_progress_reopens_original_and_keeps_old_download(
    client, sample_dxf, auth_user, tmp_path, monkeypatch
):
    import ezdxf
    from web.backend import main

    directory = tmp_path / "library"
    store = LocalDocumentStore(directory)
    monkeypatch.setattr(main, "_document_store", store)
    uid = auth_user["uid"]
    source = sample_dxf.read_bytes()
    doc = store.save_document(uid, "plan.dxf", source)
    other = store.save_document(uid, "other.dxf", source)
    route = f"/api/documents/{doc.doc_id}"
    other_sid = client.post(f"/api/documents/{other.doc_id}/load").json()["session_id"]
    sid = {"session_id": client.post(route + "/load").json()["session_id"]}
    handle = ezdxf.readfile(sample_dxf).modelspace().query("LINE").first.dxf.handle
    client.post("/api/plan", json={**sid, "prompt": f"move {handle} by (7, 2)"}).raise_for_status()
    client.post("/api/apply", json={**sid, "selected_ops": [0]}).raise_for_status()
    edited = client.get("/api/download", params=sid).content
    assert store.get_working_dxf(uid, doc.doc_id) == edited
    with monkeypatch.context() as patch:

        def unavailable(*args):
            raise OSError("disk unavailable")

        patch.setattr(store, "clear_work_progress", unavailable)
        failed_clear = client.delete(route + "/work-progress")
    assert failed_clear.status_code == 503 and "retry" in failed_clear.json()["detail"]
    assert store.get_working_dxf(uid, doc.doc_id) == edited
    resumed = client.post(route + "/load")
    assert resumed.json()["session_id"] == sid["session_id"]
    retry = client.delete(route + "/work-progress")
    retry.raise_for_status()
    assert retry.json() == {"status": "cleared", "doc_id": doc.doc_id}
    stale_save = client.post(route + "/save-progress")
    assert stale_save.status_code == 404
    assert store.get_work_snapshot(uid, doc.doc_id) == (None, None)
    original_session = main.session_mgr.get(sid["session_id"], uid)
    assert original_session.document_id == ""
    assert main.session_mgr.get(other_sid, uid).document_id == other.doc_id
    assert client.get("/api/download", params=sid).content == edited
    delivery = tmp_path / "old-session.dxf"
    delivery.write_bytes(edited)
    moved = ezdxf.readfile(delivery).entitydb[handle].dxf.start
    assert moved == ezdxf.readfile(sample_dxf).entitydb[handle].dxf.start + (7, 2, 0)
    undo = client.post("/api/undo", json=sid)
    undo.raise_for_status()
    assert undo.json()["undone"] and "temporary edit" in undo.json()["library_warning"]
    assert store.get_work_snapshot(uid, doc.doc_id) == (None, None)
    # Reconnect and normal open use the fresh session. Simulate an API restart and reopen SQLite.
    fresh = client.post("/api/session/reconnect", json={"document_id": doc.doc_id}).json()
    assert fresh["session_id"] != sid["session_id"] and not fresh["has_edited"]
    assert client.post(route + "/load").json()["session_id"] == fresh["session_id"]
    main.session_mgr.delete(fresh["session_id"])
    monkeypatch.setattr(main, "_document_store", LocalDocumentStore(directory))
    reopened = client.post(route + "/load").json()
    assert not reopened["restored"] and not reopened["has_edited"]
    downloaded = client.get(
        "/api/dxf", params={"session_id": reopened["session_id"], "type": "original"}
    )
    assert downloaded.content == source


def test_cancelled_library_reset_finishes_before_queued_save_and_reopen(
    sample_dxf_bytes, auth_user, tmp_path, monkeypatch
):
    import asyncio
    from threading import Event

    from web.backend import main

    from cad_dxf_agent.models.work_progress_schema import WorkProgress

    store = LocalDocumentStore(tmp_path / "library")
    uid = auth_user["uid"]
    doc = store.save_document(uid, "plan.dxf", sample_dxf_bytes)
    store.save_work_progress(
        uid, doc.doc_id, WorkProgress(user_id=uid, doc_id=doc.doc_id, last_prompt="before")
    )
    monkeypatch.setattr(main, "_document_store", store)
    old, _, _ = main._open_library_session(doc.doc_id, auth_user)
    entered, release = Event(), Event()
    clear = store.clear_work_progress

    def slow_clear(*args):
        entered.set()
        assert release.wait(5)
        return clear(*args)

    monkeypatch.setattr(store, "clear_work_progress", slow_clear)

    async def run():
        reset = asyncio.create_task(main.clear_document_progress(doc.doc_id, auth_user))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            reset.cancel()
            save = asyncio.create_task(main._save_work_progress(old, uid))
            reopen = asyncio.create_task(main.load_document(doc.doc_id, auth_user))
            await asyncio.sleep(0)
            assert not save.done() and not reopen.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await reset
        assert not await save
        opened = await reopen
        assert opened["session_id"] != old.session_id and not opened["restored"]

    asyncio.run(run())
    assert store.get_work_snapshot(uid, doc.doc_id) == (None, None)


@pytest.mark.parametrize("failure", ["first_page", "next_page", "metadata"])
def test_unavailable_hosted_listing_fails_reads_and_upload_admission(
    client, auth_user, monkeypatch, failure
):
    from unittest.mock import Mock

    from web.backend import main

    from cad_dxf_agent.models.document_schema import UserDocument

    uid = auth_user["uid"]
    doc = UserDocument(user_id=uid, filename="shop.dxf", file_size_bytes=17)
    blob = Mock()
    blob.name = f"documents/{uid}/{doc.doc_id}/metadata.json"
    blob.generation = 1
    blob.download_as_bytes.return_value = doc.model_dump_json().encode()
    corrupt = Mock()
    corrupt.name = f"documents/{uid}/corrupt/metadata.json"
    corrupt.download_as_bytes.return_value = b"invalid UTF-8: \xff"
    bucket = Mock()
    store = GCSDocumentStore()
    monkeypatch.setattr(store, "_bucket", lambda: bucket)
    monkeypatch.setattr(main, "_document_store", store)
    bucket.list_blobs.return_value = []
    assert client.get("/api/documents").json() == {"documents": []}

    def unavailable(**kwargs):
        if failure == "first_page":
            raise OSError("first page unavailable")
        yield blob
        if failure == "next_page":
            raise OSError("next page unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(bucket.list_blobs, "side_effect", unavailable)
        if failure == "metadata":
            patch.setattr(blob.download_as_bytes, "side_effect", OSError("metadata unavailable"))
        for response in (
            client.get("/api/documents"),
            client.get("/api/documents/usage"),
            client.post("/api/documents", files={"file": ("new.dxf", b"new", "application/dxf")}),
        ):
            assert response.status_code == 503 and "retry" in response.json()["detail"]
        bucket.blob.assert_not_called()

    bucket.list_blobs.return_value = [corrupt, blob]
    assert client.get("/api/documents").json()["documents"] == [doc.model_dump(mode="json")]
    usage = client.get("/api/documents/usage").json()
    assert usage["used_bytes"] == 17 and usage["document_count"] == 1


def test_preview_limits_apply_to_each_source_and_failures_can_retry(client, tmp_path, monkeypatch):
    import ezdxf
    from ezdxf.addons.drawing import matplotlib as drawing
    from web.backend import main

    from cad_dxf_agent.models.work_progress_schema import WorkProgress

    store = LocalDocumentStore(tmp_path / "library")
    monkeypatch.setattr(main, "_document_store", store)
    monkeypatch.setattr(main, "RENDER_ENTITY_LIMIT", 1)
    doc = ezdxf.new()
    doc.modelspace().add_line((0, 0), (10, 0))
    edited = tmp_path / "edited.dxf"
    doc.saveas(edited)
    doc.modelspace().add_circle((0, 10), 2)
    original = tmp_path / "original.dxf"
    doc.saveas(original)
    record = client.post(
        "/api/documents", files={"file": ("plan.dxf", original.read_bytes())}
    ).json()["document"]
    store.save_work_progress(
        record["user_id"],
        record["doc_id"],
        WorkProgress(user_id=record["user_id"], doc_id=record["doc_id"], has_working_dxf=True),
        edited,
    )
    session = client.post("/api/session/reconnect", json={"document_id": record["doc_id"]}).json()
    params = {"session_id": session["session_id"]}
    plot = drawing.qsave
    calls = []

    def interrupted(*args, **kwargs):
        calls.append(args[1])
        Path(args[1]).write_bytes(b"incomplete preview")
        raise OSError("interrupted plot")

    monkeypatch.setattr(drawing, "qsave", interrupted)
    assert client.get("/api/render", params={**params, "type": "original"}).status_code == 422
    assert calls == []
    assert client.get("/api/render", params={**params, "type": "edited"}).status_code == 422
    assert len(calls) == 1 and not Path(calls[0]).exists()
    for role, path in [("original", original), ("edited", edited)]:
        assert client.get("/api/dxf", params={**params, "type": role}).content == path.read_bytes()
    monkeypatch.setattr(drawing, "qsave", plot)
    png = client.get("/api/render", params={**params, "type": "edited"})
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")
    monkeypatch.setattr(drawing, "qsave", interrupted)
    assert client.get("/api/render", params={**params, "type": "edited"}).content == png.content
    assert len(calls) == 1
