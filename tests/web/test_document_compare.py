"""Tests for compare-from-library endpoint (EPIC-CAD-15 Story 8)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.core.document_store import InMemoryDocumentStore

starlette = pytest.importorskip("starlette", reason="web backend tests require fastapi/starlette")

SAMPLE_DXF_CONTENT = b"0\nSECTION\n2\nHEADER\n0\nENDSEC\n0\nEOF\n"


@pytest.fixture(autouse=True)
def _use_inmemory_doc_store(monkeypatch):
    """Force InMemoryDocumentStore for all tests in this module."""
    import web.backend.main as main_mod

    store = InMemoryDocumentStore()
    monkeypatch.setattr(main_mod, "_document_store", store)
    yield store
    monkeypatch.setattr(main_mod, "_document_store", None)


@pytest.mark.web
class TestCompareLibraryDocuments:
    def test_compare_reports_originals_and_returns_native_overlay(
        self, client, tmp_path, _use_inmemory_doc_store
    ):
        from web.backend.main import session_mgr

        from cad_dxf_agent.models.work_progress_schema import WorkProgress

        store = _use_inmemory_doc_store
        user = "test-user-123"
        fixtures = Path(__file__).parents[1] / "fixtures" / "revision" / "clean"
        master_bytes = (fixtures / "master.dxf").read_bytes()
        revision_bytes = (fixtures / "revision.dxf").read_bytes()
        master = store.save_document(user, "issued A.dxf", master_bytes)
        revision = store.save_document(user, "issued B.dxf", revision_bytes)
        store.save_work_progress(
            user,
            master.doc_id,
            WorkProgress(user_id=user, doc_id=master.doc_id, has_working_dxf=True),
            fixtures / "revision.dxf",
        )
        active = session_mgr.list_user_sessions(user)
        body = {"master_doc_id": master.doc_id, "revision_doc_id": revision.doc_id}
        response = client.post("/api/documents/compare", json=body)
        assert response.status_code == 200
        report = response.json()["data"]
        assert report["total_changes"] == 4
        assert report["sources"] == {
            role: {
                "doc_id": doc.doc_id,
                "filename": doc.filename,
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
            for role, doc, raw in (
                ("master", master, master_bytes),
                ("revision", revision, revision_bytes),
            )
        }
        entries = json.loads(report["changelog"])["entries"]
        move = next(entry for entry in entries if entry["master_handle"] == "56")
        assert (move["category"], move["revision_handle"], move["layer"]) == (
            "moved",
            "56",
            "STRUCTURAL",
        )
        overlay = client.post("/api/documents/compare?output=overlay", json=body)
        assert overlay.status_code == 200
        path = tmp_path / "download.dxf"
        path.write_bytes(overlay.content)
        layers = {entity.dxf.layer for entity in ezdxf.readfile(path).modelspace()}
        assert {"AI_ADDED", "AI_MOVED", "AI_MODIFIED"} <= layers
        assert store.get_working_dxf(user, master.doc_id) == revision_bytes
        assert store.get_file_data(user, master.doc_id) == master_bytes
        assert session_mgr.list_user_sessions(user) == active

    def test_failure_removes_working_files_and_leaves_sessions_alone(
        self, client, sample_dxf_bytes, _use_inmemory_doc_store, monkeypatch
    ):
        from web.backend.main import session_mgr

        from cad_dxf_agent.core.comparison.engine import ComparisonEngine

        directories = []

        def fail(self, master, revision, config):
            directories.append(master.parent)
            raise OSError("comparison interrupted")

        monkeypatch.setattr(ComparisonEngine, "compare", fail)
        user = "test-user-123"
        doc = _use_inmemory_doc_store.save_document(user, "floor.dxf", sample_dxf_bytes)
        active = session_mgr.list_user_sessions(user)
        response = client.post(
            "/api/documents/compare",
            json={"master_doc_id": doc.doc_id, "revision_doc_id": doc.doc_id},
        )
        assert response.status_code == 500
        assert len(directories) == 1
        assert not directories[0].exists()
        assert session_mgr.list_user_sessions(user) == active

    def test_compare_with_nonexistent_master_returns_404(
        self, client, sample_dxf_bytes, _use_inmemory_doc_store
    ):
        store = _use_inmemory_doc_store
        revision = store.save_document("test-user-123", "revision.dxf", sample_dxf_bytes)

        resp = client.post(
            "/api/documents/compare",
            json={
                "master_doc_id": "nonexistent-master",
                "revision_doc_id": revision.doc_id,
            },
        )
        assert resp.status_code == 404
        assert "master" in resp.json()["detail"].lower()

    def test_compare_with_nonexistent_revision_returns_404(
        self, client, sample_dxf_bytes, _use_inmemory_doc_store
    ):
        store = _use_inmemory_doc_store
        master = store.save_document("test-user-123", "master.dxf", sample_dxf_bytes)

        resp = client.post(
            "/api/documents/compare",
            json={
                "master_doc_id": master.doc_id,
                "revision_doc_id": "nonexistent-revision",
            },
        )
        assert resp.status_code == 404
        assert "revision" in resp.json()["detail"].lower()

    def test_compare_same_document_works(self, client, sample_dxf_bytes, _use_inmemory_doc_store):
        """Self-comparing a document (master == revision) is valid and returns zero changes."""
        store = _use_inmemory_doc_store
        doc = store.save_document("test-user-123", "plan.dxf", sample_dxf_bytes)

        resp = client.post(
            "/api/documents/compare",
            json={
                "master_doc_id": doc.doc_id,
                "revision_doc_id": doc.doc_id,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["total_changes"] == 0
        assert json.loads(resp.json()["data"]["changelog"])["entries"] == []

    def test_compare_respects_user_isolation(self, sample_dxf_bytes, _use_inmemory_doc_store):
        """User B cannot use user A's documents in a compare."""
        from web.backend.main import app, get_user

        store = _use_inmemory_doc_store
        doc_a = store.save_document("user-a", "master.dxf", sample_dxf_bytes)
        doc_b = store.save_document("user-b", "revision.dxf", sample_dxf_bytes)

        async def _user_b():
            return {"uid": "user-b", "email": "b@example.com"}

        app.dependency_overrides[get_user] = _user_b
        from starlette.testclient import TestClient

        with TestClient(app, raise_server_exceptions=False) as client_b:
            # user-b tries to use user-a's doc as master
            resp = client_b.post(
                "/api/documents/compare",
                json={
                    "master_doc_id": doc_a.doc_id,
                    "revision_doc_id": doc_b.doc_id,
                },
            )
            assert resp.status_code == 404

        app.dependency_overrides.clear()

    def test_compare_with_profile_parameter_accepted(
        self, client, sample_dxf_bytes, _use_inmemory_doc_store
    ):
        """The profile parameter is accepted without error."""
        store = _use_inmemory_doc_store
        master = store.save_document("test-user-123", "master.dxf", sample_dxf_bytes)
        revision = store.save_document("test-user-123", "revision.dxf", sample_dxf_bytes)

        resp = client.post(
            "/api/documents/compare",
            json={
                "master_doc_id": master.doc_id,
                "revision_doc_id": revision.doc_id,
                "profile": None,
            },
        )
        # Either succeeds (200) or fails gracefully; must not be a validation error
        assert resp.status_code != 422

    def test_compare_requires_master_doc_id(self, client):
        """Missing master_doc_id returns a validation error."""
        resp = client.post(
            "/api/documents/compare",
            json={"revision_doc_id": "some-rev"},
        )
        assert resp.status_code == 422

    def test_compare_requires_revision_doc_id(self, client):
        """Missing revision_doc_id returns a validation error."""
        resp = client.post(
            "/api/documents/compare",
            json={"master_doc_id": "some-master"},
        )
        assert resp.status_code == 422
