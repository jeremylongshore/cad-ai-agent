"""Tests for POST /api/revision/* endpoints.

Uses real pipeline components: ComparisonEngine, alignment, applier.
Factory helpers build deterministic DXF pairs for each scenario.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import ezdxf
import pytest


@pytest.mark.web
class TestRevisionUpload:
    """Tests for POST /api/revision/upload."""

    def test_revision_upload(self, client, upload_dxf, tmp_path):
        """Upload a revision DXF, verify 200 + session state."""
        from tests.helpers.comparison_factory import _build_base

        session_id, _ = upload_dxf
        revision_bytes = _build_base(tmp_path / "revision.dxf").read_bytes()

        resp = client.post(
            f"/api/revision/upload?session_id={session_id}",
            files={"file": ("revision.dxf", revision_bytes, "application/octet-stream")},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["session_id"] == session_id
        assert data["filename"] == "revision.dxf"
        raw_revision = client.get("/api/dxf", params={"session_id": session_id, "type": "revision"})
        assert raw_revision.status_code == 200
        assert raw_revision.content == revision_bytes

        # Verify session state
        from web.backend.main import session_mgr

        session = session_mgr._sessions[session_id]
        assert session.revision_path is not None
        assert session.revision_path.exists()

    def test_revision_upload_non_dxf(self, client, upload_dxf):
        """Reject non-DXF files with 400."""
        session_id, _ = upload_dxf
        resp = client.post(
            f"/api/revision/upload?session_id={session_id}",
            files={"file": ("notes.txt", b"hello world", "text/plain")},
        )
        assert resp.status_code == 400
        assert "dxf" in resp.json()["detail"].lower()

    def test_revision_upload_requires_auth(self, unauth_client):
        """Unauthenticated requests must be rejected with 401."""
        resp = unauth_client.post(
            "/api/revision/upload?session_id=anything",
            files={"file": ("revision.dxf", b"data", "application/octet-stream")},
        )
        assert resp.status_code == 401


@pytest.mark.web
class TestRevisionAlign:
    """Tests for POST /api/revision/align."""

    @pytest.fixture
    def session_with_identical_revision(self, client, tmp_path):
        """Upload master + identical revision, return session_id."""
        from tests.helpers.comparison_factory import _build_base

        master_bytes = _build_base(tmp_path / "master.dxf").read_bytes()
        revision_bytes = _build_base(tmp_path / "revision.dxf").read_bytes()

        resp = client.post(
            "/api/upload",
            files={"file": ("master.dxf", master_bytes, "application/octet-stream")},
        )
        assert resp.status_code == 200
        session_id = resp.json()["session_id"]

        resp = client.post(
            f"/api/revision/upload?session_id={session_id}",
            files={"file": ("revision.dxf", revision_bytes, "application/octet-stream")},
        )
        assert resp.status_code == 200
        return session_id

    @pytest.fixture
    def session_with_offset_revision(self, client, tmp_path):
        """Upload master + offset revision, return session_id."""
        from tests.helpers.comparison_factory import make_offset_pair

        master_path, revision_path = make_offset_pair(tmp_path)
        master_bytes = master_path.read_bytes()
        revision_bytes = revision_path.read_bytes()

        resp = client.post(
            "/api/upload",
            files={"file": ("master.dxf", master_bytes, "application/octet-stream")},
        )
        assert resp.status_code == 200
        session_id = resp.json()["session_id"]

        resp = client.post(
            f"/api/revision/upload?session_id={session_id}",
            files={"file": ("revision.dxf", revision_bytes, "application/octet-stream")},
        )
        assert resp.status_code == 200
        return session_id

    def test_revision_align_auto(self, client, session_with_identical_revision):
        """Auto-align identical pair — should succeed with identity method."""
        session_id = session_with_identical_revision
        resp = client.post(
            "/api/revision/align",
            json={"session_id": session_id},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["method"] == "identity"
        assert data["confidence"] >= 0.9
        assert "diagnostics" in data

    def test_revision_align_with_control_points(self, client, session_with_offset_revision):
        """Offset pair with manual control points — should succeed with manual method."""
        session_id = session_with_offset_revision
        resp = client.post(
            "/api/revision/align",
            json={
                "session_id": session_id,
                "control_points": ["0,0:5,3", "100,0:105,3", "0,100:5,103"],
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["method"] == "manual"
        assert data["confidence"] > 0

    def test_revision_align_no_revision(self, client, upload_dxf):
        """Align without a revision file should return 400."""
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/revision/align",
            json={"session_id": session_id},
        )
        assert resp.status_code == 400
        assert "revision" in resp.json()["detail"].lower()

    def test_revision_align_requires_auth(self, unauth_client):
        """Unauthenticated requests must be rejected with 401."""
        resp = unauth_client.post(
            "/api/revision/align",
            json={"session_id": "anything"},
        )
        assert resp.status_code == 401


@pytest.mark.web
class TestRevisionDiff:
    """Tests for POST /api/revision/diff."""

    @pytest.fixture
    def session_with_moved_revision(self, client, tmp_path):
        """Upload master + moved-entity revision, return session_id."""
        from tests.helpers.comparison_factory import make_moved_entity_pair

        master_path, revision_path = make_moved_entity_pair(tmp_path, dx=10.0, dy=5.0)

        resp = client.post(
            "/api/upload",
            files={"file": ("master.dxf", master_path.read_bytes(), "application/octet-stream")},
        )
        assert resp.status_code == 200
        session_id = resp.json()["session_id"]

        resp = client.post(
            f"/api/revision/upload?session_id={session_id}",
            files={
                "file": ("revision.dxf", revision_path.read_bytes(), "application/octet-stream")
            },
        )
        assert resp.status_code == 200
        return session_id

    def test_revision_diff_returns_ops(self, client, session_with_moved_revision):
        """Diff returns ops with op_ids and statuses."""
        session_id = session_with_moved_revision
        resp = client.post(
            "/api/revision/diff",
            json={"session_id": session_id},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "ops" in data
        assert "summary" in data
        assert "total_changes" in data
        assert "changelog" in data
        assert data["total_changes"] > 0

        # Each op has required fields
        for op in data["ops"]:
            assert "op_id" in op
            assert "op_type" in op
            assert "target_handle" in op
            assert "target_layer" in op
            assert "description" in op
            assert "confidence" in op
            assert "status" in op

    def test_revision_diff_includes_spatial_data(self, client, session_with_moved_revision):
        """Diff ops include from_point, to_point, and bbox for click-to-focus."""
        session_id = session_with_moved_revision
        resp = client.post(
            "/api/revision/diff",
            json={"session_id": session_id},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["ops"]) > 0

        for op in data["ops"]:
            # All ops must include the spatial keys (may be null for add/delete)
            assert "from_point" in op
            assert "to_point" in op
            assert "bbox" in op

            # At least one of from_point/to_point should be non-null
            has_spatial = op["from_point"] is not None or op["to_point"] is not None
            assert has_spatial, f"Op {op['op_id']} has no spatial data"

            # If bbox present, validate structure
            if op["bbox"] is not None:
                bbox = op["bbox"]
                assert bbox["min_x"] <= bbox["max_x"]
                assert bbox["min_y"] <= bbox["max_y"]

            # Centroids should be dicts with x/y
            for pt_key in ("from_point", "to_point"):
                pt = op[pt_key]
                if pt is not None:
                    assert "x" in pt and "y" in pt
                    assert isinstance(pt["x"], (int, float))
                    assert isinstance(pt["y"], (int, float))

    def test_revision_diff_no_revision(self, client, upload_dxf):
        """Diff without a revision file should return 400."""
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/revision/diff",
            json={"session_id": session_id},
        )
        assert resp.status_code == 400
        assert "revision" in resp.json()["detail"].lower()

    def test_revision_diff_requires_auth(self, unauth_client):
        """Unauthenticated requests must be rejected with 401."""
        resp = unauth_client.post(
            "/api/revision/diff",
            json={"session_id": "anything"},
        )
        assert resp.status_code == 401


@pytest.mark.web
class TestRevisionApprove:
    """Tests for POST /api/revision/approve."""

    @pytest.fixture
    def session_with_ops(self, client, tmp_path):
        """Upload, upload revision, diff — return (session_id, ops)."""
        from tests.helpers.comparison_factory import make_moved_entity_pair

        master_path, revision_path = make_moved_entity_pair(tmp_path, dx=10.0, dy=5.0)

        resp = client.post(
            "/api/upload",
            files={"file": ("master.dxf", master_path.read_bytes(), "application/octet-stream")},
        )
        session_id = resp.json()["session_id"]

        client.post(
            f"/api/revision/upload?session_id={session_id}",
            files={
                "file": ("revision.dxf", revision_path.read_bytes(), "application/octet-stream")
            },
        )

        diff_resp = client.post(
            "/api/revision/diff",
            json={"session_id": session_id},
        )
        assert diff_resp.status_code == 200
        ops = diff_resp.json()["ops"]
        return session_id, ops

    def test_review_excludes_weak_text_match_and_applies_eligible_addition(
        self, client, tmp_path, auth_user
    ):
        from tests.helpers.comparison_factory import make_low_confidence_text_pair

        master, revision = make_low_confidence_text_pair(tmp_path)
        upload = client.post("/api/upload", files={"file": (master.name, master.read_bytes())})
        sid = {"session_id": upload.json()["session_id"]}
        client.post(
            "/api/revision/upload",
            params=sid,
            files={"file": (revision.name, revision.read_bytes())},
        ).raise_for_status()
        ops = client.post("/api/revision/diff", json=sid).json()["ops"]
        (weak,) = [op for op in ops if op["requires_force"]]
        (eligible,) = [op for op in ops if not op["requires_force"]]
        assert weak["confidence"] == 0.50
        assert weak["status"] == "pending"
        approve = {"op_id": weak["op_id"], "action": "approve"}
        reject_other = {"op_id": eligible["op_id"], "action": "reject"}
        invalid = client.post(
            "/api/revision/approve", json={**sid, "approvals": [reject_other, approve]}
        )
        assert invalid.status_code == 400
        assert "Refine" in invalid.json()["detail"]
        approved = client.post(
            "/api/revision/approve",
            json={**sid, "approvals": [{**approve, "action": "reject", "reviewer": "forged"}]},
        )
        assert approved.json()["approved_count"] == approved.json()["rejected_count"] == 1
        run = client.post("/api/revision/apply", json=sid).json()
        assert (run["success_count"], run["failure_count"]) == (1, 0)
        download = client.get("/api/revision/download", params={**sid, "run_id": run["run_id"]})
        with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
            out = tmp_path / "downloaded.dxf"
            out.write_bytes(archive.read(f"master.updated.{run['run_id']}.dxf"))
            metadata = json.loads(archive.read("run_metadata.json"))
            result = json.loads(archive.read("apply_result.json"))
        assert metadata["run_id"] == result["run_id"] == run["run_id"]
        assert metadata["output_drawing"]["filename"] == f"master.updated.{run['run_id']}.dxf"
        assert metadata["output_drawing"]["sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
        assert metadata["master_hash"] == hashlib.sha256(master.read_bytes()).hexdigest()
        review = metadata["review"]
        assert review["schema_version"] == 1
        assert review["approval_set"]["config"]["force_required_threshold"] == 0.60
        decisions = {d["op_id"]: d for d in review["approval_set"]["decisions"]}
        assert decisions[weak["op_id"]]["status"] == "rejected"
        assert decisions[weak["op_id"]]["reviewer"] == {
            "source": "browser_session",
            "identifier": auth_user["uid"],
        }
        assert decisions[eligible["op_id"]]["reviewer"] is None
        assert {op["op_id"] for op in review["operations"]} == set(decisions)
        assert [op["op_id"] for op in result["applied"]] == [eligible["op_id"]]
        drawing = ezdxf.readfile(out).modelspace()
        assert drawing.query("TEXT").first.dxf.text == "AAA"
        assert len(drawing.query("LINE")) == 1

    def test_revision_approve_ops(self, client, session_with_ops):
        """Approve ops, verify status changes."""
        session_id, ops = session_with_ops
        if not ops:
            pytest.skip("No ops to approve")

        # Approve first op, reject second if exists
        approvals = [{"op_id": ops[0]["op_id"], "action": "approve"}]
        if len(ops) > 1:
            approvals.append({"op_id": ops[1]["op_id"], "action": "reject"})

        resp = client.post(
            "/api/revision/approve",
            json={"session_id": session_id, "approvals": approvals},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "ops" in data
        assert "pending_count" in data
        assert "approved_count" in data
        assert "rejected_count" in data

    def test_retry_preserves_decision_audit_and_already_published_bundle(
        self, client, session_with_ops, auth_user
    ):
        from web.backend.main import session_mgr

        sid, ops = session_with_ops
        session = session_mgr._sessions[sid]
        endpoint = "/api/revision/approve"
        body = {
            "session_id": sid,
            "review_token": session.revision_review_token,
            "approvals": [{"op_id": op["op_id"], "action": "approve"} for op in ops],
        }
        receipt = client.post(endpoint, json=body).json()
        original = session.approval_set.model_dump()
        assert original["decisions"]
        assert all(
            d["decided_at"] and d["reviewer"]["identifier"] == auth_user["uid"]
            for d in original["decisions"]
        )
        run = client.post("/api/revision/apply", json={"session_id": sid}).json()
        query = {"session_id": sid, "run_id": run["run_id"]}
        bundle = client.get("/api/revision/download", params=query)
        bundle.raise_for_status()
        assert client.post(endpoint, json=body).json() == receipt
        assert session.approval_set.model_dump() == original
        assert client.get("/api/revision/download", params=query).content == bundle.content

        changed = [{**body["approvals"][0], "action": "reject"}]
        conflict = client.post(endpoint, json={**body, "approvals": changed})
        assert conflict.status_code == 409
        assert conflict.json()["detail"]["current_review"] == receipt
        assert client.get("/api/revision/download", params=query).content == bundle.content
        newest = client.post(
            endpoint, json={**body, "review_token": receipt["review_token"], "approvals": changed}
        ).json()
        delayed = client.post(endpoint, json=body)
        assert delayed.status_code == 409
        assert delayed.json()["detail"]["current_review"] == newest
        assert newest["rejected_count"] == 1

    def test_fresh_diff_invalidates_decision_retry_even_for_its_original_owner(
        self, client, session_with_ops, monkeypatch
    ):
        from web.backend import main as backend

        sid, ops = session_with_ops
        session = backend.session_mgr._sessions[sid]
        body = {
            "session_id": sid,
            "review_token": session.revision_review_token,
            "approvals": [{"op_id": ops[0]["op_id"], "action": "reject"}],
        }
        endpoint = "/api/revision/approve"
        assert client.post(endpoint, json=body).status_code == 200
        with monkeypatch.context() as patch:
            patch.setitem(
                backend.app.dependency_overrides, backend.get_user, lambda: {"uid": "other"}
            )
            assert client.post(endpoint, json=body).status_code == 404
        fresh = client.post("/api/revision/diff", json={"session_id": sid}).json()
        conflict = client.post(endpoint, json=body)
        assert conflict.status_code == 409
        current = conflict.json()["detail"]["current_review"]
        assert current["review_token"] == current["comparison_token"] == fresh["review_token"]
        assert current["rejected_count"] == 0
        with session.revision_path.open("rb") as source:
            upload = client.post(
                "/api/revision/upload",
                params={"session_id": sid},
                files={"file": ("replacement.dxf", source.read())},
            )
        upload.raise_for_status()
        cleared = client.post(endpoint, json=body)
        assert cleared.status_code == 409
        assert cleared.json()["detail"]["current_review"] is None

    def test_unversioned_decision_supersedes_prior_retry(self, client, session_with_ops):
        sid, ops = session_with_ops
        endpoint = "/api/revision/approve"
        base = {"session_id": sid, "approvals": []}
        initial = client.post(endpoint, json=base).json()
        item = {"op_id": ops[0]["op_id"], "action": "approve"}
        body = {**base, "approvals": [item], "review_token": initial["review_token"]}
        confirmed = client.post(endpoint, json=body)
        confirmed.raise_for_status()
        legacy = client.post(endpoint, json={**base, "approvals": [{**item, "action": "reject"}]})
        legacy.raise_for_status()
        assert legacy.json()["review_token"] != confirmed.json()["review_token"]
        conflict = client.post(endpoint, json=body)
        assert conflict.status_code == 409
        assert conflict.json()["detail"]["current_review"] == legacy.json()

    def test_competing_versioned_decisions_publish_one_winner(self, client, session_with_ops):
        from concurrent.futures import ThreadPoolExecutor

        from web.backend.main import session_mgr

        sid, ops = session_with_ops
        token = session_mgr._sessions[sid].revision_review_token

        def decide(action):
            return client.post(
                "/api/revision/approve",
                json={
                    "session_id": sid,
                    "review_token": token,
                    "approvals": [{"op_id": ops[0]["op_id"], "action": action}],
                },
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(decide, ("approve", "reject")))
        winner, stale = sorted(responses, key=lambda r: r.status_code)
        assert (winner.status_code, stale.status_code) == (200, 409)
        assert stale.json()["detail"]["current_review"] == winner.json()

    def test_revision_approve_no_diff(self, client, upload_dxf):
        """Approve without running diff first should return 400."""
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/revision/approve",
            json={
                "session_id": session_id,
                "approvals": [{"op_id": "fake", "action": "approve"}],
            },
        )
        assert resp.status_code == 400

    def test_revision_approve_invalid_action(self, client, session_with_ops):
        """Invalid action should be rejected by Pydantic validation (422)."""
        session_id, ops = session_with_ops
        if not ops:
            pytest.skip("No ops")

        resp = client.post(
            "/api/revision/approve",
            json={
                "session_id": session_id,
                "approvals": [{"op_id": ops[0]["op_id"], "action": "maybe"}],
            },
        )
        assert resp.status_code == 422

    def test_revision_approve_requires_auth(self, unauth_client):
        """Unauthenticated requests must be rejected with 401."""
        resp = unauth_client.post(
            "/api/revision/approve",
            json={
                "session_id": "anything",
                "approvals": [{"op_id": "x", "action": "approve"}],
            },
        )
        assert resp.status_code == 401


@pytest.mark.web
class TestRevisionApply:
    """Tests for POST /api/revision/apply."""

    @pytest.fixture
    def session_ready_to_apply(self, client, tmp_path):
        """Full setup: upload → revision upload → diff → approve all → return session_id."""
        from tests.helpers.comparison_factory import make_added_removed_pair

        master_path, revision_path = make_added_removed_pair(tmp_path)

        resp = client.post(
            "/api/upload",
            files={"file": ("master.dxf", master_path.read_bytes(), "application/octet-stream")},
        )
        session_id = resp.json()["session_id"]

        client.post(
            f"/api/revision/upload?session_id={session_id}",
            files={
                "file": ("revision.dxf", revision_path.read_bytes(), "application/octet-stream")
            },
        )

        diff_resp = client.post(
            "/api/revision/diff",
            json={"session_id": session_id},
        )
        assert diff_resp.status_code == 200
        ops = diff_resp.json()["ops"]

        # Approve all pending ops
        pending_ops = [op for op in ops if op["status"] == "pending"]
        if pending_ops:
            client.post(
                "/api/revision/approve",
                json={
                    "session_id": session_id,
                    "approvals": [
                        {"op_id": op["op_id"], "action": "approve"} for op in pending_ops
                    ],
                },
            )

        return session_id

    def test_concurrent_keyed_requests_publish_once(
        self, client, session_ready_to_apply, monkeypatch
    ):
        from concurrent.futures import ThreadPoolExecutor

        from web.backend import main as backend

        body = {"session_id": session_ready_to_apply}
        headers = {"Idempotency-Key": "same-intent"}
        sealed = []
        seal = backend.seal_archive

        def count_publications(directory):
            sealed.append(directory)
            seal(directory)

        monkeypatch.setattr(backend, "seal_archive", count_publications)

        def apply(_):
            response = client.post("/api/revision/apply", json=body, headers=headers)
            assert response.status_code == 200
            return response.json()

        with ThreadPoolExecutor(max_workers=4) as pool:
            runs = list(pool.map(apply, range(4)))
        assert all(run == runs[0] for run in runs) and len(sealed) == 1
        query = {**body, "run_id": runs[0]["run_id"]}
        archive = client.get("/api/revision/download", params=query)
        assert archive.status_code == 200
        assert archive.content == (sealed[0] / "revision_bundle.zip").read_bytes()
        assert hashlib.sha256(archive.content).hexdigest() == runs[0]["bundle_sha256"]

    @pytest.mark.parametrize("new_headers", [{}, {"Idempotency-Key": "new-intent"}])
    def test_new_apply_supersedes_old_key(self, client, session_ready_to_apply, new_headers):
        body = {"session_id": session_ready_to_apply}
        old_key = {"Idempotency-Key": "previous-intent"}
        first = client.post("/api/revision/apply", json=body, headers=old_key).json()
        second = client.post("/api/revision/apply", json=body, headers=new_headers).json()
        assert first["run_id"] != second["run_id"]
        conflict = client.post("/api/revision/apply", json=body, headers=old_key)
        assert conflict.status_code == 409 and "superseded" in conflict.json()["detail"]
        assert (
            client.get(
                "/api/revision/download", params={**body, "run_id": second["run_id"]}
            ).status_code
            == 200
        )

    def test_stale_review_rejects_first_apply_and_replay(self, client, session_ready_to_apply):
        body = {"session_id": session_ready_to_apply}
        diff = client.post("/api/revision/diff", json=body).json()
        op = diff["ops"][0]["op_id"]
        choice = client.post(
            "/api/revision/approve", json={**body, "approvals": [{"op_id": op, "action": "reject"}]}
        ).json()
        assert choice["review_token"] != diff["review_token"]
        key = {"Idempotency-Key": "approval"}
        assert (
            client.post(
                "/api/revision/apply",
                json={**body, "review_token": diff["review_token"]},
                headers=key,
            ).status_code
            == 409
        )
        run = client.post(
            "/api/revision/apply",
            json={**body, "review_token": choice["review_token"]},
            headers=key,
        )
        assert run.status_code == 200
        assert client.post("/api/revision/diff", json=body).status_code == 200
        assert client.post("/api/revision/apply", json=body, headers=key).status_code == 409
        assert not Path(run.json()["bundle_dir"]).exists()

    @pytest.mark.parametrize("problem", ["altered", "missing", "master", "revision"])
    def test_replay_checks_the_sources_and_sealed_bytes(
        self, client, session_ready_to_apply, problem
    ):
        from web.backend.main import session_mgr

        body = {"session_id": session_ready_to_apply}
        key = {"Idempotency-Key": "recover"}
        first = client.post("/api/revision/apply", json=body, headers=key).json()
        archive = Path(first["bundle_dir"]) / "revision_bundle.zip"
        session = session_mgr._sessions[session_ready_to_apply]
        if problem == "missing":
            archive.unlink()
        elif problem == "altered":
            # Still a readable ZIP with the original metadata and run ID.
            with archive.open("ab") as stream:
                stream.write(b"changed after publication")
        else:
            source = session.original_path if problem == "master" else session.revision_path
            with source.open("ab") as stream:
                stream.write(b"changed after review")
        response = client.post("/api/revision/apply", json=body, headers=key)
        assert response.status_code == 409
        assert session.apply_result.run_id == first["run_id"]
        if problem in ("missing", "altered"):
            assert (
                client.get(
                    "/api/revision/download", params={**body, "run_id": first["run_id"]}
                ).status_code
                == 409
            )

    def test_retry_after_interrupted_publication(self, client, session_ready_to_apply, monkeypatch):
        from web.backend import main as backend

        body = {"session_id": session_ready_to_apply}
        key = {"Idempotency-Key": "interrupted"}
        prior = client.post("/api/revision/apply", json=body).json()
        seal = backend.seal_archive

        def interrupt(_):
            raise OSError("simulated interruption")

        with monkeypatch.context() as patch:
            patch.setattr(backend, "seal_archive", interrupt)
            assert client.post("/api/revision/apply", json=body, headers=key).status_code == 500
        assert backend.seal_archive is seal
        assert (
            client.get(
                "/api/revision/download", params={**body, "run_id": prior["run_id"]}
            ).status_code
            == 200
        )
        recovered = client.post("/api/revision/apply", json=body, headers=key)
        assert recovered.status_code == 200
        assert client.post("/api/revision/apply", json=body, headers=key).json() == recovered.json()

    def test_key_scoped_to_session_and_owner(self, client, session_ready_to_apply):
        from web.backend import main as backend

        body = {"session_id": session_ready_to_apply}
        key = {"Idempotency-Key": "shared-key"}
        original = client.post("/api/revision/apply", json=body, headers=key).json()
        first_session = backend.session_mgr._sessions[session_ready_to_apply]
        owner = backend.app.dependency_overrides[backend.get_user]
        backend.app.dependency_overrides[backend.get_user] = lambda: {"uid": "second-tester"}
        try:
            assert client.post("/api/revision/apply", json=body, headers=key).status_code == 404
            second = client.post(
                "/api/upload",
                files={"file": ("another.dxf", first_session.original_path.read_bytes())},
            ).json()
            sid = second["session_id"]
            assert (
                client.post(
                    "/api/revision/upload",
                    params={"session_id": sid},
                    files={"file": ("revision.dxf", first_session.revision_path.read_bytes())},
                ).status_code
                == 200
            )
            assert client.post("/api/revision/diff", json={"session_id": sid}).status_code == 200
            other = client.post("/api/revision/apply", json={"session_id": sid}, headers=key)
            assert other.status_code == 200 and other.json()["run_id"] != original["run_id"]
        finally:
            backend.app.dependency_overrides[backend.get_user] = owner
        assert client.post("/api/revision/apply", json=body, headers=key).json() == original

    def test_repeat_apply_downloads_only_the_named_run(
        self, client, session_ready_to_apply, tmp_path
    ):
        sid = session_ready_to_apply
        body = {"session_id": sid}
        first = client.post("/api/revision/apply", json=body).json()
        previous = client.get("/api/revision/download", params={**body, "run_id": first["run_id"]})
        second = client.post("/api/revision/apply", json=body).json()
        assert first["run_id"] != second["run_id"]
        assert not Path(first["bundle_dir"]).exists()
        stale = client.get("/api/revision/download", params={**body, "run_id": first["run_id"]})
        assert stale.status_code == 409
        current = client.get("/api/revision/download", params=body)
        for response, run in ((previous, first), (current, second)):
            assert response.status_code == 200
            rid = run["run_id"]
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                assert json.loads(archive.read("run_metadata.json"))["run_id"] == rid
                assert json.loads(archive.read("apply_result.json"))["run_id"] == rid
                drawings = [name for name in archive.namelist() if name.startswith("master.")]
                assert drawings == [f"master.updated.{rid}.dxf"]
                assert "diff_overlay.dxf" in archive.namelist()
                path = tmp_path / f"opened-{rid}.dxf"
                path.write_bytes(archive.read(drawings[0]))
                assert ezdxf.readfile(path).modelspace().query('LINE[layer=="STRUCTURAL"]')

    @pytest.mark.parametrize("changed_source", ["original_path", "revision_path"])
    def test_changed_source_preserves_sealed_download(
        self, client, session_ready_to_apply, changed_source
    ):
        from web.backend.main import session_mgr

        sid = session_ready_to_apply
        body = {"session_id": sid}
        session = session_mgr._sessions[sid]
        applied = client.post("/api/revision/apply", json=body)
        applied.raise_for_status()
        params = {**body, "run_id": applied.json()["run_id"]}
        prior = client.get("/api/revision/download", params=params).content
        changed_path = getattr(session, changed_source)
        doc = ezdxf.readfile(changed_path)
        doc.modelspace().add_circle((15, 18), 3)
        doc.saveas(changed_path)
        changed_bytes = changed_path.read_bytes()

        conflict = client.post("/api/revision/apply", json=body)
        assert conflict.status_code == 409
        assert "Compare the drawings again" in conflict.json()["detail"]
        retained = client.get("/api/revision/download", params=params)
        assert retained.status_code == 200
        assert retained.content == prior
        assert changed_path.read_bytes() == changed_bytes
        assert list(changed_path.parent.glob("revision-bundle-*")) == [session.bundle_dir]

        client.post("/api/revision/diff", json=body).raise_for_status()
        new = client.post("/api/revision/apply", json=body)
        new.raise_for_status()
        assert new.json()["run_id"] != params["run_id"]

    def test_missing_source_during_archive_seal_keeps_prior_run(
        self, client, session_ready_to_apply, monkeypatch
    ):
        import web.backend.main as backend

        sid = session_ready_to_apply
        body = {"session_id": sid}
        session = backend.session_mgr._sessions[sid]
        first = client.post("/api/revision/apply", json=body)
        first.raise_for_status()
        params = {**body, "run_id": first.json()["run_id"]}
        prior = client.get("/api/revision/download", params=params).content
        seal = backend.seal_archive

        def remove_source_after_seal(directory):
            seal(directory)
            session.revision_path.unlink()

        monkeypatch.setattr(backend, "seal_archive", remove_source_after_seal)
        response = client.post("/api/revision/apply", json=body)
        assert response.status_code == 409
        assert "Restore access" in response.json()["detail"]
        assert client.get("/api/revision/download", params=params).content == prior
        assert list(session.original_path.parent.glob("revision-bundle-*")) == [session.bundle_dir]

    def test_failed_retry_and_changed_decisions(self, client, session_ready_to_apply, monkeypatch):
        import web.backend.main as backend

        sid = session_ready_to_apply
        body = {"session_id": sid}
        before = client.post("/api/revision/apply", json=body).json()
        params = {**body, "run_id": before["run_id"]}
        session = backend.session_mgr._sessions[sid]
        prior = client.get("/api/revision/download", params=params).content

        def interrupted(directory):
            raise OSError("failed ZIP write")

        monkeypatch.setattr(backend, "seal_archive", interrupted)
        assert client.post("/api/revision/apply", json=body).status_code == 500
        assert client.get("/api/revision/download", params=params).content == prior
        assert list(session.original_path.parent.glob("revision-bundle-*")) == [session.bundle_dir]
        op_id = session.revision_ops[0].op_id
        changes = [{"op_id": op_id, "action": "reject"}]
        invalid = client.post(
            "/api/revision/approve",
            json={
                **body,
                "approvals": changes
                + [
                    {"op_id": "absent", "action": "approve"},
                ],
            },
        )
        assert invalid.status_code == 400
        assert client.get("/api/revision/download", params=params).content == prior
        assert (
            client.post("/api/revision/approve", json={**body, "approvals": changes}).status_code
            == 200
        )
        assert client.get("/api/revision/download", params=params).status_code == 404

    @pytest.mark.parametrize("event", ["upload", "compare", "align", "diff"])
    def test_changed_review_invalidates_prior_bundle(self, client, session_ready_to_apply, event):
        from web.backend.main import session_mgr

        sid = session_ready_to_apply
        session = session_mgr._sessions[sid]
        body = {"session_id": sid}
        assert client.post("/api/revision/apply", json=body).status_code == 200
        if event in {"upload", "compare"}:
            url = "/api/compare" if event == "compare" else "/api/revision/upload"
            response = client.post(
                url, params=body, files={"file": ("new.dxf", session.original_path.read_bytes())}
            )
        else:
            response = client.post(f"/api/revision/{event}", json=body)
        assert response.status_code == 200
        assert client.get("/api/revision/download", params=body).status_code == 404
        if event != "diff":
            assert client.post("/api/revision/apply", json=body).status_code == 400

    def test_legacy_bundle_recovers_only_verified_run_files(self, client, session_ready_to_apply):
        from web.backend.main import session_mgr

        sid = session_ready_to_apply
        body = {"session_id": sid}
        run = client.post("/api/revision/apply", json=body).json()
        session = session_mgr._sessions[sid]
        legacy = session.original_path.parent / "bundle"
        session.bundle_dir.rename(legacy)
        session.bundle_dir = legacy
        (legacy / "revision_bundle.zip").write_bytes(b"unrelated old archive")
        (legacy / "master.updated.deadbeef.dxf").write_bytes(b"prior geometry")
        response = client.get("/api/revision/download", params=body)
        assert response.status_code == 200
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            assert set(archive.namelist()) == {
                "run_metadata.json",
                "apply_result.json",
                f"master.updated.{run['run_id']}.dxf",
            }
        session.revision_path.write_bytes(b"superseded")
        assert client.get("/api/revision/download", params=body).status_code == 409

    def test_revision_apply_creates_bundle(self, client, session_ready_to_apply):
        """Apply creates a bundle directory with artifacts."""
        session_id = session_ready_to_apply
        resp = client.post(
            "/api/revision/apply",
            json={"session_id": session_id},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "run_id" in data
        assert "success_count" in data
        assert "failure_count" in data
        assert "bundle_dir" in data

        # Verify session state
        from web.backend.main import session_mgr

        session = session_mgr._sessions[session_id]
        assert session.bundle_dir is not None
        assert session.bundle_dir.exists()

    def test_revision_apply_no_diff(self, client, upload_dxf):
        """Apply without diff should return 400."""
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/revision/apply",
            json={"session_id": session_id},
        )
        assert resp.status_code == 400

    def test_revision_apply_requires_auth(self, unauth_client):
        """Unauthenticated requests must be rejected with 401."""
        resp = unauth_client.post(
            "/api/revision/apply",
            json={"session_id": "anything"},
        )
        assert resp.status_code == 401


@pytest.mark.web
class TestRevisionDownload:
    """Tests for GET /api/revision/download."""

    def test_revision_download_zip(self, client, tmp_path):
        """Download returns a valid zip file after full pipeline."""
        from tests.helpers.comparison_factory import make_added_removed_pair

        master_path, revision_path = make_added_removed_pair(tmp_path)

        # Full pipeline
        resp = client.post(
            "/api/upload",
            files={"file": ("master.dxf", master_path.read_bytes(), "application/octet-stream")},
        )
        session_id = resp.json()["session_id"]

        client.post(
            f"/api/revision/upload?session_id={session_id}",
            files={
                "file": ("revision.dxf", revision_path.read_bytes(), "application/octet-stream")
            },
        )

        diff_resp = client.post(
            "/api/revision/diff",
            json={"session_id": session_id},
        )
        ops = diff_resp.json()["ops"]
        pending_ops = [op for op in ops if op["status"] == "pending"]
        if pending_ops:
            client.post(
                "/api/revision/approve",
                json={
                    "session_id": session_id,
                    "approvals": [
                        {"op_id": op["op_id"], "action": "approve"} for op in pending_ops
                    ],
                },
            )

        client.post(
            "/api/revision/apply",
            json={"session_id": session_id},
        )

        # Download
        resp = client.get(f"/api/revision/download?session_id={session_id}")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/zip"

        # Verify it's a valid zip
        buf = io.BytesIO(resp.content)
        with zipfile.ZipFile(buf) as zf:
            names = zf.namelist()
            assert len(names) > 0
            # Should contain at least the updated master and metadata
            assert any("updated" in n for n in names)
            assert any("metadata" in n for n in names)

    def test_downloaded_revision_preserves_native_labels_and_block_instances(
        self, client, tmp_path
    ):
        doc = ezdxf.new()
        doc.modelspace().add_line((0, 0), (5, 0))
        doc.blocks.new("DEVICE").add_line((0, 0), (1, 0))
        existing = doc.modelspace().add_blockref("DEVICE", (30, 0))
        existing.add_attrib("ID", "KEEP", (30, 1))
        path = tmp_path / "drawing.dxf"
        doc.saveas(path)
        upload = client.post("/api/upload", files={"file": ("master.dxf", path.read_bytes())})
        upload.raise_for_status()
        sid = {"session_id": upload.json()["session_id"]}
        raw = r"{\C1;VERIFY}\PFINISH"
        doc.modelspace().add_mtext(
            raw,
            dxfattribs={
                "insert": (12, 18, 9),
                "char_height": 3,
                "width": 21,
                "rotation": 22,
            },
        )
        doc.blocks.get("DEVICE")[0].dxf.end = (0, 4)
        existing.dxf.row_count = 3
        existing.dxf.row_spacing = 8
        reference = doc.modelspace().add_blockref(
            "DEVICE", (2, 5, 9), dxfattribs={"rotation": 18, "xscale": -2}
        )
        reference.add_attrib("ID", "S1", (2, 7, 9))
        doc.saveas(path)
        client.post(
            "/api/revision/upload", params=sid, files={"file": ("revision.dxf", path.read_bytes())}
        ).raise_for_status()
        ops = client.post("/api/revision/diff", json=sid).json()["ops"]
        assert any("separate revision definition" in op["description"] for op in ops)
        assert any("3 placements" in op["description"] for op in ops)
        client.post(
            "/api/revision/approve",
            json={
                **sid,
                "approvals": [{"op_id": op["op_id"], "action": "approve"} for op in ops],
            },
        ).raise_for_status()
        run = client.post("/api/revision/apply", json=sid).json()
        assert (run["success_count"], run["failure_count"]) == (4, 0)
        response = client.get("/api/revision/download", params={**sid, "run_id": run["run_id"]})
        response.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            metadata = json.loads(archive.read("run_metadata.json"))
            path.write_bytes(archive.read(metadata["output_drawing"]["filename"]))
        restored = ezdxf.readfile(path)
        model = restored.modelspace()
        previous, ref = model.query("INSERT")
        assert previous.dxf.handle == existing.dxf.handle
        assert previous.dxf.name == ref.dxf.name
        assert previous.get_attrib_text("ID") == "KEEP"
        assert previous.dxf.insert == (30, 0, 0)
        assert [tuple(r.dxf.insert) for r in previous.multi_insert()] == [
            (30, 0, 0),
            (30, 8, 0),
            (30, 16, 0),
        ]
        assert (ref.dxf.insert, ref.dxf.rotation, ref.dxf.xscale) == ((2, 5, 9), 18, -2)
        assert restored.blocks.get("DEVICE")[0].dxf.end == (1, 0, 0)
        assert restored.blocks.get(ref.dxf.name)[0].dxf.end == (0, 4, 0)
        (tag,) = ref.attribs
        assert (tag.dxf.tag, tag.dxf.text, tag.dxf.insert) == ("ID", "S1", (2, 7, 9))
        (note,) = model.query("MTEXT")
        assert note.text == raw
        assert (note.dxf.insert, note.dxf.char_height, note.dxf.width, note.dxf.rotation) == (
            (12, 18, 9),
            3,
            21,
            22,
        )

    def test_revision_download_no_bundle(self, client, upload_dxf):
        """Download without apply should return 404."""
        session_id, _ = upload_dxf
        resp = client.get(f"/api/revision/download?session_id={session_id}")
        assert resp.status_code == 404

    def test_revision_download_missing_session(self, client):
        """Download with nonexistent session should return 404."""
        resp = client.get("/api/revision/download?session_id=nonexistent000")
        assert resp.status_code == 404


@pytest.mark.web
class TestRevisionEndToEnd:
    """Full pipeline integration test."""

    def test_revision_flow_end_to_end(self, client, tmp_path):
        """upload → revision upload → align → diff → approve → apply → download."""
        from tests.helpers.comparison_factory import make_offset_pair

        master_path, revision_path = make_offset_pair(tmp_path, dx=5.0, dy=3.0)

        # 1. Upload master
        resp = client.post(
            "/api/upload",
            files={"file": ("master.dxf", master_path.read_bytes(), "application/octet-stream")},
        )
        assert resp.status_code == 200
        session_id = resp.json()["session_id"]

        # 2. Upload revision
        resp = client.post(
            f"/api/revision/upload?session_id={session_id}",
            files={
                "file": ("revision.dxf", revision_path.read_bytes(), "application/octet-stream")
            },
        )
        assert resp.status_code == 200

        # 3. Align
        resp = client.post(
            "/api/revision/align",
            json={"session_id": session_id},
        )
        assert resp.status_code == 200
        assert resp.json()["confidence"] > 0

        # 4. Diff
        resp = client.post(
            "/api/revision/diff",
            json={"session_id": session_id},
        )
        assert resp.status_code == 200
        diff_data = resp.json()
        assert "ops" in diff_data

        # 5. Approve all pending
        ops = diff_data["ops"]
        pending_ops = [op for op in ops if op["status"] == "pending"]
        if pending_ops:
            resp = client.post(
                "/api/revision/approve",
                json={
                    "session_id": session_id,
                    "approvals": [
                        {"op_id": op["op_id"], "action": "approve"} for op in pending_ops
                    ],
                },
            )
            assert resp.status_code == 200

        # 6. Apply
        resp = client.post(
            "/api/revision/apply",
            json={"session_id": session_id},
        )
        assert resp.status_code == 200
        assert "run_id" in resp.json()

        # 7. Download
        resp = client.get(f"/api/revision/download?session_id={session_id}")
        assert resp.status_code == 200
        buf = io.BytesIO(resp.content)
        with zipfile.ZipFile(buf) as zf:
            assert len(zf.namelist()) > 0


@pytest.mark.web
@pytest.mark.parametrize("partial", [False, True])
def test_zip_labels_failed_and_partial_drawings(client, tmp_path, partial):
    doc = ezdxf.new()
    for x in (0, 20, 60):
        doc.modelspace().add_line((x, 0), (x, 10))
    master = tmp_path / "issued.dxf"
    revision = tmp_path / "revision.dxf"
    doc.saveas(master)
    # An unbound external definition cannot be delivered in a standalone DXF.
    doc.blocks.new("NEW-FITTING", dxfattribs={"flags": 4, "xref_path": "supplier.dxf"})
    doc.modelspace().add_blockref("NEW-FITTING", (90, 80))
    if partial:
        doc.modelspace().add_line((50, 60, -3), (64, 60, 10), dxfattribs={"layer": "NEW-LINES"})
    doc.saveas(revision)
    upload = client.post("/api/upload", files={"file": (master.name, master.read_bytes())})
    body = {"session_id": upload.json()["session_id"]}
    assert (
        client.post(
            "/api/revision/upload",
            params=body,
            files={"file": (revision.name, revision.read_bytes())},
        ).status_code
        == 200
    )
    ops = client.post("/api/revision/diff", json=body).json()["ops"]
    changes = [{"op_id": op["op_id"], "action": "approve"} for op in ops]
    assert (
        client.post("/api/revision/approve", json={**body, "approvals": changes}).status_code == 200
    )
    headers = {"Idempotency-Key": "recover-diagnostics"}
    run = client.post("/api/revision/apply", json=body, headers=headers).json()
    assert run["apply_outcome"] == ("partial" if partial else "failed")
    replay = client.post("/api/revision/apply", json=body, headers=headers)
    assert replay.status_code == 200 and replay.json() == run
    response = client.get("/api/revision/download", params={**body, "run_id": run["run_id"]})
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        meta = json.loads(archive.read("run_metadata.json"))
        assert meta["success_count"] == int(partial)
        assert meta["failure_count"] == 1
        drawings = [name for name in archive.namelist() if name.startswith("master.")]
        if partial:
            assert drawings == [f"master.partial.{run['run_id']}.dxf"]
            reopened = tmp_path / "reopened.dxf"
            reopened.write_bytes(archive.read(drawings[0]))
            line = ezdxf.readfile(reopened).modelspace().query('LINE[layer=="NEW-LINES"]').first
            assert tuple(line.dxf.start) == (50, 60, -3)
            assert tuple(line.dxf.end) == (64, 60, 10)
        else:
            assert drawings == []
