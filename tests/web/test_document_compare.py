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


@pytest.mark.web
@pytest.mark.parametrize("with_manifest", [False, True])
def test_library_quantity_packet_matches_originals_and_cli(
    client, tmp_path, _use_inmemory_doc_store, with_manifest
):
    from zipfile import ZipFile

    from cad_dxf_agent.core.takeoff_comparison import compare_takeoff
    from cad_dxf_agent.core.takeoff_review import load_review, verified_source_drawings

    fixtures = Path(__file__).parents[1] / "fixtures" / "revision" / "clean"
    before, after = fixtures / "master.dxf", fixtures / "revision.dxf"
    store = _use_inmemory_doc_store
    master = store.save_document("test-user-123", "issued A.dxf", before.read_bytes())
    revision = store.save_document("test-user-123", "issued B.dxf", after.read_bytes())
    body = {"master_doc_id": master.doc_id, "revision_doc_id": revision.doc_id, "unit": "ft"}
    route = "/api/documents/quantities"
    response = client.post(route, json=body)
    assert response.status_code == 200, response.text
    preview = response.json()
    schedule = compare_takeoff(before, after, unit="ft")
    schedule.before.filename, schedule.after.filename = master.filename, revision.filename
    assert preview["schedule"] == schedule.model_dump(mode="json")
    assert not preview["actions"]
    packet_body = {**body, "schedule_sha256": preview["schedule_sha256"]}
    assert client.post(route + "/packet", json={**packet_body, "unit": "m"}).status_code == 409
    suffix = "?with_manifest=true" if with_manifest else ""
    packet = client.post(route + "/packet" + suffix, json=packet_body)
    assert packet.status_code == 200 and packet.headers["content-type"] == "application/zip"
    archive = tmp_path / "packet.zip"
    archive.write_bytes(packet.content)
    with ZipFile(archive) as zipped:
        assert zipped.testzip() is None
        assert ("manifest.json" in zipped.namelist()) == with_manifest
        assert zipped.read("before.dxf") == before.read_bytes()
        assert zipped.read("after.dxf") == after.read_bytes()
        assert zipped.read("changes.pdf").startswith(b"%PDF")
        assert b"Measured delta" in zipped.read("quantities.csv")
        zipped.extractall(tmp_path)
    review = load_review(tmp_path / "review.json")
    assert review.model_dump(mode="json") == preview
    with verified_source_drawings(review, tmp_path / "before.dxf", tmp_path / "after.dxf"):
        pass


@pytest.mark.web
def test_library_quantity_request_checks_sources(client, sample_dxf_bytes, _use_inmemory_doc_store):
    store = _use_inmemory_doc_store
    own = store.save_document("test-user-123", "original.dxf", sample_dxf_bytes)
    other = store.save_document("someone-else", "other.dxf", sample_dxf_bytes)
    route = "/api/documents/quantities"
    body = {"master_doc_id": own.doc_id, "revision_doc_id": other.doc_id, "unit": "ft"}
    assert client.post(route, json=body).status_code == 404
    assert (
        client.post(route + "/packet", json={**body, "schedule_sha256": "0" * 64}).status_code
        == 404
    )
    assert client.post(route + "/packet", json=body).status_code == 422
    pdf = store.save_document("test-user-123", "sheet.pdf", b"%PDF")
    assert client.post(route, json={**body, "master_doc_id": pdf.doc_id}).status_code == 422
    assert client.post(route, json={**body, "unit": "acres"}).status_code == 422


@pytest.mark.web
def test_library_reviews_reopen_append_and_reject_changed_evidence(client, _use_inmemory_doc_store):
    store = _use_inmemory_doc_store
    root = Path(__file__).parents[1] / "fixtures" / "revision" / "clean"
    user = "test-user-123"
    master = store.save_document(user, "issued.dxf", (root / "master.dxf").read_bytes())
    revision = store.save_document(user, "addendum.dxf", (root / "revision.dxf").read_bytes())
    body = {"master_doc_id": master.doc_id, "revision_doc_id": revision.doc_id, "unit": "ft"}
    route = "/api/documents/quantities"
    measured = client.post(route, json=body)
    schedule = measured.json()["schedule"]
    row = next(item for item in schedule["rows"] if item["scope"] == "STRUCTURAL")
    source = {**body, "schedule_sha256": measured.json()["schedule_sha256"]}
    previous = measured
    history = []
    for fields in (
        {"decision": "rfi", "note": "Confirm temporary work?", "minutes": 2},
        {"decision": "corrected", "before": 295.28, "after": 325.28, "note": "Exclude temporary"},
        {"decision": "reopened"},
        {"decision": "accepted"},
    ):
        action = {"row_id": row["row_id"], "reviewer": "QA estimator", **fields}
        result = client.post(
            route + "/review", json={**source, "review_json": previous.text, "action": action}
        )
        assert result.status_code == 200, result.text
        saved = result.json()
        assert saved["actions"][:-1] == history
        assert saved["actions"][-1].items() >= action.items()
        assert saved["schedule"] == schedule
        previous, history = result, saved["actions"]
    restore = {**source, "review_json": previous.text}
    assert client.post(route + "/review", json=restore).json() == previous.json()
    invalid = {**action, "decision": "corrected", "note": "fraction", "before": 0, "after": 0.001}
    assert client.post(route + "/review", json={**restore, "action": invalid}).status_code == 422
    changed = previous.json()
    changed["schedule"]["rows"][0]["after"] = 123456
    foreign = store.save_document("another-owner", "x.dxf", (root / "revision.dxf").read_bytes())
    for suffix in ("/review", "/packet"):
        assert (
            client.post(
                route + suffix, json={**restore, "revision_doc_id": foreign.doc_id}
            ).status_code
            == 404
        )
        assert client.post(route + suffix, json={**restore, "unit": "m"}).status_code == 409
        assert (
            client.post(
                route + suffix, json={**restore, "review_json": json.dumps(changed)}
            ).status_code
            == 422
        )


@pytest.mark.web
def test_library_source_views_locate_added_symbol_and_check_evidence(
    client, _use_inmemory_doc_store, monkeypatch
):
    import base64
    import builtins
    from io import BytesIO

    from PIL import Image

    root = Path(__file__).parents[1] / "fixtures" / "revision" / "clean"
    store = _use_inmemory_doc_store
    user = "test-user-123"
    master = store.save_document(user, "issued.dxf", (root / "master.dxf").read_bytes())
    revision = store.save_document(user, "addendum.dxf", (root / "revision.dxf").read_bytes())
    body = {"master_doc_id": master.doc_id, "revision_doc_id": revision.doc_id, "unit": "ft"}
    route = "/api/documents/quantities"
    review = client.post(route, json=body).json()
    row = next(item for item in review["schedule"]["rows"] if item["scope"] == "OUTLET")
    evidence = {**body, "row_id": row["row_id"], "schedule_sha256": review["schedule_sha256"]}
    route += "/source-views"
    response = client.post(route, json=evidence)
    assert response.status_code == 200, response.text
    views = response.json()
    assert (
        views["row_id"] == row["row_id"] and views["schedule_sha256"] == review["schedule_sha256"]
    )
    assert (
        views["before"]["handles"] == []
        and "No contributing geometry" in views["before"]["location"]
    )
    assert views["after"]["handles"] == ["5E"] and "X [44.2, 45.8]" in views["after"]["location"]
    assert "Y [14.2, 15.8]" in views["after"]["location"]
    for side in ("before", "after"):
        with Image.open(
            BytesIO(base64.b64decode(views[side]["png_base64"], validate=True))
        ) as image:
            assert image.format == "PNG" and image.width > 1200
            colors = image.convert("RGB").getcolors(image.width * image.height)
            red = sum(count for count, (r, g, b) in colors if r > 100 and g < r / 2 and b < r / 2)
            assert (red > 0) == (side == "after")
    assert client.post(route, json={**evidence, "row_id": "0" * 64}).status_code == 422
    assert client.post(route, json={**evidence, "unit": "m"}).status_code == 409
    foreign = store.save_document("someone-else", "sheet.dxf", (root / "master.dxf").read_bytes())
    assert client.post(route, json={**evidence, "master_doc_id": foreign.doc_id}).status_code == 404
    review["schedule"]["rows"][0]["after"] = 98765
    assert (
        client.post(route, json={**evidence, "review_json": json.dumps(review)}).status_code == 422
    )

    original_import = builtins.__import__

    def without_draw(name, *args, **kwargs):
        if name == "matplotlib":
            raise ImportError(name)
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_draw)
    unavailable = client.post(route, json=evidence)
    assert unavailable.status_code == 503
    detail = unavailable.json()["detail"]
    assert "cad-dxf-agent[draw]" in detail
    assert 'install -r web/backend/requirements-pillow.txt ".[draw]"' in detail
    assert "python scripts/verify_pillow.py" in detail


@pytest.mark.web
def test_saved_review_replays_original_rules_and_binds_both_owned_sources(
    client, _use_inmemory_doc_store
):
    from cad_dxf_agent.core.takeoff_review import load_review, schedule_digest

    root = Path(__file__).parents[1] / "fixtures/revision/table_names"
    store = _use_inmemory_doc_store
    master = store.save_document(
        "test-user-123", "renamed A.dxf", (root / "issued.dxf").read_bytes()
    )
    revision = store.save_document(
        "test-user-123", "renamed B.dxf", (root / "revised.dxf").read_bytes()
    )
    body = {"master_doc_id": master.doc_id, "revision_doc_id": revision.doc_id, "unit": "ft"}
    route = "/api/documents/quantities/review"
    saved = load_review(root / "review-v13.json")
    evidence = {
        **body,
        "review_json": saved.model_dump_json(),
        "schedule_sha256": saved.schedule_sha256,
    }
    reopened = client.post(route, json=evidence)
    assert reopened.status_code == 200 and reopened.json() == saved.model_dump(mode="json")
    assert client.post(route, json={**evidence, "unit": "m"}).status_code == 409
    assert client.post(route, json={**evidence, "schedule_sha256": "0" * 64}).status_code == 409
    swapped = {**evidence, "master_doc_id": revision.doc_id, "revision_doc_id": master.doc_id}
    assert "source hash differs" in client.post(route, json=swapped).json()["detail"]

    # A consistent review digest alone cannot establish that the measurements are genuine.
    row = next(row for row in saved.schedule.rows if row.scope == "Conduit")
    row.before = 127.51
    row.delta = 1
    saved.schedule_sha256 = schedule_digest(saved.schedule)
    mismatch = client.post(
        route,
        json={
            **body,
            "review_json": saved.model_dump_json(),
            "schedule_sha256": saved.schedule_sha256,
        },
    )
    assert mismatch.status_code == 409 and "do not reproduce" in mismatch.json()["detail"]


@pytest.mark.web
def test_library_csv_verifies_complete_historical_review(client, _use_inmemory_doc_store):
    from zipfile import ZipFile

    root = Path(__file__).parents[1] / "fixtures/revision/table_names"
    store = _use_inmemory_doc_store
    before = store.save_document(
        "test-user-123", "before-copy.dxf", (root / "issued.dxf").read_bytes()
    )
    after = store.save_document(
        "test-user-123", "after-copy.dxf", (root / "revised.dxf").read_bytes()
    )
    foreign = store.save_document(
        "another-user", "after-copy.dxf", (root / "revised.dxf").read_bytes()
    )
    with ZipFile(root / "sender-v13.zip") as packet:
        evidence = packet.read("review.json").decode()
        expected = packet.read("quantities.csv")
    body = {
        "master_doc_id": before.doc_id,
        "revision_doc_id": after.doc_id,
        "unit": "ft",
        "schedule_sha256": json.loads(evidence)["schedule_sha256"],
        "review_json": evidence,
    }
    route = "/api/documents/quantities/csv"
    csv = client.post(route, json=body)
    assert csv.status_code == 200 and csv.content == expected
    assert csv.headers["content-type"].startswith("text/csv")
    for update, status in [
        ({"unit": "m"}, 409),
        ({"schedule_sha256": "0" * 64}, 409),
        ({"master_doc_id": after.doc_id, "revision_doc_id": before.doc_id}, 409),
        ({"revision_doc_id": foreign.doc_id}, 404),
    ]:
        response = client.post(route, json={**body, **update})
        assert (
            response.status_code == status
            and response.headers["content-type"] == "application/json"
        )
