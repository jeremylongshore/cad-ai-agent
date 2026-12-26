"""Stored drawing sets survive a new SQLite store and keep independent work revisions."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import ezdxf
import pytest
from web.backend import main

from cad_dxf_agent.core.document_store import InMemoryDocumentStore
from cad_dxf_agent.core.local_document_store import (
    LIBRARY_DATABASE,
    LocalDocumentStore,
    snapshot_local_library,
)
from cad_dxf_agent.models.work_progress_schema import WorkProgress

SETS = Path(__file__).parents[1] / "fixtures/revision/xrefs"


def upload(name="project.zip"):
    return {"archive": ("project.zip", (SETS / name).read_bytes(), "application/zip")}


def digest(response):
    assert response.status_code == 200, response.text
    return sha256(response.content).hexdigest()


def save(client):
    data = {"host": "site.dxf"}
    reviewed = digest(client.post("/api/xrefs", files=upload(), data=data))
    data["reviewed"] = reviewed
    result = client.post("/api/xrefs/save", files=upload(), data=data)
    assert result.status_code == 200, result.text
    return result.json()["document"]


def test_snapshot_restart_and_approved_export(client, tmp_path, monkeypatch, auth_user):
    uid = auth_user["uid"]
    store = LocalDocumentStore(tmp_path / "live")
    monkeypatch.setattr(main, "_document_store", store)
    doc = save(client)
    key = doc["doc_id"]
    route = f"/api/documents/{key}/drawing-set"
    assert doc["metadata"]["drawing_count"] == 4
    stored = store.get_file_data(uid, key)
    assert len(stored) == doc["file_size_bytes"]
    assert store.get_file_data("other", key) is None
    auth_user["uid"] = "other"
    assert client.post(route).status_code == 404
    auth_user["uid"] = uid
    with ZipFile(BytesIO(stored)) as bundle:
        host = bundle.read("site.dxf")
        assert "unused.dxf" not in bundle.namelist()
        assert main._library_original(store, uid, key, "Host")[1] == host
    original = digest(client.post(route))
    path = tmp_path / "host.dxf"
    path.write_bytes(host)
    native = ezdxf.readfile(path)
    native.entitydb["3E"].dxf.start = (2, 5)
    native.saveas(path)
    progress = WorkProgress(user_id=uid, doc_id=key, has_working_dxf=True, edit_count=1)
    store.save_work_progress(uid, key, progress, path)
    assert client.post(route, data={"reviewed": original}).status_code == 409
    restored = tmp_path / "restored"
    restored.mkdir()
    snapshot_local_library(tmp_path / "live", restored / LIBRARY_DATABASE)
    reopened = LocalDocumentStore(restored)
    monkeypatch.setattr(main, "_document_store", reopened)
    assert client.post(f"/api/documents/{key}/load").json()["restored"]
    assert store.clear_work_progress(uid, key)
    edited = client.post(route)
    assert edited.headers["X-Drawing-Revision"] == "working"
    assert digest(edited) != original
    delivery = client.post(route, data={"reviewed": digest(edited)})
    assert delivery.status_code == 200
    with ZipFile(BytesIO(delivery.content)) as output, ZipFile(BytesIO(stored)) as archive:
        assert output.read("site.dxf") == path.read_bytes()
        for name in ("discipline/frame.dxf", "steel/rail.dxf", "survey/rail.dxf"):
            assert output.read(name) == archive.read(name)
    assert digest(client.post(route, data={"original": "true"})) == original
    assert client.post(route, data={"original": "true", "reviewed": original}).content == stored
    deleted = client.delete(f"/api/documents/{key}")
    assert deleted.status_code == 200
    assert client.post(route).status_code == 404
    assert reopened.get_file_data(uid, key) is None


def test_changed_archive_quota_and_corrupted_library(client, monkeypatch):
    from cad_dxf_agent.core import document_store

    store = InMemoryDocumentStore()
    monkeypatch.setattr(main, "_document_store", store)
    data = {"host": "site.dxf"}
    data["reviewed"] = digest(client.post("/api/xrefs", files=upload(), data=data))
    assert (
        client.post("/api/xrefs/save", files=upload("extended.zip"), data=data).status_code == 409
    )
    with monkeypatch.context() as context:
        context.setattr(document_store, "MAX_TOTAL_STORAGE_BYTES", 1)
        assert client.post("/api/xrefs/save", files=upload(), data=data).status_code == 413
    assert not client.get("/api/documents").json()["documents"]
    doc = save(client)
    key = doc["doc_id"]
    store._file_data[key] = b"changed"
    assert client.post(f"/api/documents/{key}/drawing-set").status_code == 409
    assert client.post(f"/api/documents/{key}/load").status_code == 409


@pytest.mark.parametrize("route", ["/api/xrefs/save", "/api/documents/foreign/drawing-set"])
def test_authentication_required(unauth_client, route, monkeypatch):
    monkeypatch.delenv("CAD_WEB_DEV_MODE", raising=False)
    assert unauth_client.post(route, files=upload(), data={"reviewed": "a" * 64}).status_code == 401


@pytest.mark.parametrize("remove", [True, False])
def test_recipient_is_told_which_drawing_changed(client, monkeypatch, remove):
    store = InMemoryDocumentStore()
    monkeypatch.setattr(main, "_document_store", store)
    doc = save(client)
    modified = BytesIO()
    saved = store.get_file_data(doc["user_id"], doc["doc_id"])
    with ZipFile(BytesIO(saved)) as original, ZipFile(modified, "w") as z:
        for name in original.namelist():
            data = original.read(name)
            if name == "steel/rail.dxf":
                if remove:
                    continue
                data = data.replace(b"6.0\n", b"8.0\n")
                assert data != original.read(name)
            z.writestr(name, data)
    response = client.post("/api/xrefs", files={"archive": ("set.zip", modified.getvalue())})
    assert response.status_code == 409
    assert "steel/rail.dxf" in response.json()["detail"]
    assert "cad-xrefs-" not in response.text
