"""Exercise workstation library configuration and restart through the web entry points."""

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
    scratch = client.post("/api/upload", files={"file": ("plan.dxf", source)}).json()["file_info"]
    loaded = client.post(route + "/load").json()
    info = loaded["file_info"]
    assert scratch == info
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
