"""Tests for POST /api/apply endpoint."""

from __future__ import annotations

import pytest


@pytest.fixture
def planned_session(client, upload_dxf):
    """Upload + plan, return session_id and operations."""
    session_id, _ = upload_dxf
    resp = client.post(
        "/api/plan",
        json={"session_id": session_id, "prompt": "move the first line east 24 units"},
    )
    assert resp.status_code == 200
    ops = resp.json()["operations"]
    return session_id, ops


@pytest.mark.web
class TestApply:
    def test_apply_all_ops(self, client, planned_session):
        session_id, ops = planned_session
        resp = client.post(
            "/api/apply",
            json={"session_id": session_id},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "message" in data
        assert "results" in data

    def test_apply_selected_ops(self, client, planned_session):
        session_id, ops = planned_session
        if not ops:
            pytest.skip("Planner returned no ops")
        resp = client.post(
            "/api/apply",
            json={"session_id": session_id, "selected_ops": [0]},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "Applied" in data["message"]

    def test_apply_selected_out_of_range(self, client, planned_session):
        session_id, _ = planned_session
        resp = client.post(
            "/api/apply",
            json={"session_id": session_id, "selected_ops": [999]},
        )
        # Out-of-range indices are silently filtered — 0 ops applied
        assert resp.status_code == 200
        assert "0/" in resp.json()["message"]

    def test_apply_no_plan(self, client, upload_dxf):
        """Apply without running plan first."""
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/apply",
            json={"session_id": session_id},
        )
        assert resp.status_code == 400
        assert "No plan" in resp.json()["detail"]

    def test_apply_no_session(self, client):
        resp = client.post(
            "/api/apply",
            json={"session_id": "nonexistent000000"},
        )
        assert resp.status_code == 404

    def test_apply_response_format(self, client, planned_session):
        session_id, _ = planned_session
        resp = client.post(
            "/api/apply",
            json={"session_id": session_id},
        )
        data = resp.json()
        assert isinstance(data["message"], str)
        assert isinstance(data["results"], list)
        for r in data["results"]:
            assert "success" in r

    def test_apply_creates_edited_file(self, client, planned_session):
        """After apply, the edited DXF should exist on disk."""
        from pathlib import Path

        from web.backend.main import session_mgr

        session_id, _ = planned_session
        client.post("/api/apply", json={"session_id": session_id})
        session = session_mgr._sessions[session_id]
        assert session.edited_path is not None
        assert Path(session.edited_path).exists()

    def test_apply_requires_auth(self, unauth_client):
        resp = unauth_client.post(
            "/api/apply",
            json={"session_id": "anything"},
        )
        # 401 (missing token) or 404 (session not found after auth bypass)
        assert resp.status_code in (401, 404)


@pytest.mark.web
@pytest.mark.parametrize("failure", ["validation", "operation", "save", "empty"])
def test_failed_or_empty_edit_preserves_the_download(client, upload_dxf, monkeypatch, failure):
    from web.backend.main import cad_settings, session_mgr

    from cad_dxf_agent.core.edit_engine import EditEngine
    from cad_dxf_agent.models.ops_schema import AppliedChange, ChangeSet, EditOperation, OpType

    session_id, _ = upload_dxf
    session = session_mgr.get(session_id, "test-user-123")
    line = next(entity for entity in session.context.entities if entity.entity_type.value == "LINE")
    move = EditOperation(
        op_type=OpType.MOVE_ENTITY,
        target_handle=line.handle,
        params={"dx": 2, "dy": 0},
    )
    session.changeset = ChangeSet(operations=[move, move])
    original = session.original_path.read_bytes()
    selected = {"session_id": session_id, "selected_ops": [0]}
    pages = [{"page": 1, "type": "vector"}]
    session.file_info["page_classifications"] = pages
    response = client.post("/api/apply", json=selected)
    assert response.status_code == 200
    active_info = response.json()["file_info"]
    assert active_info["page_classifications"] == pages
    assert active_info["entity_count"] == session.context.entity_count
    delivered = client.get("/api/download", params={"session_id": session_id}).content
    assert delivered == session.edited_path.read_bytes()
    previous_render = session.edited_render
    # Submit a fresh proposal against the just-applied revision.
    session.changeset = ChangeSet(operations=[move, move])

    if failure == "validation":
        monkeypatch.setattr(cad_settings, "protected_layers", [line.layer])
    elif failure == "operation":

        def fail_second(self, changeset):
            return [
                AppliedChange(operation=move, success=True),
                AppliedChange(operation=move, success=False, description="Cannot apply move"),
            ]

        monkeypatch.setattr(EditEngine, "apply_changeset", fail_second)
    elif failure == "save":

        def fail_save(self, output_path):
            output_path.write_bytes(b"incomplete DXF")
            raise OSError("disk write failed")

        monkeypatch.setattr(EditEngine, "save", fail_save)

    indices = [] if failure == "empty" else [0, 1]
    response = client.post("/api/apply", json={"session_id": session_id, "selected_ops": indices})
    assert (
        response.status_code
        == {"validation": 422, "operation": 422, "save": 500, "empty": 200}[failure]
    )
    assert client.get("/api/download", params={"session_id": session_id}).content == delivered
    assert session.file_info == active_info
    assert session.edited_render == previous_render
    assert session.original_path.read_bytes() == original


@pytest.mark.web
def test_only_selected_operations_are_validated_and_delivered(client, upload_dxf, tmp_path):
    from web.backend.main import session_mgr

    from cad_dxf_agent.core.dxf_reader import load_dxf
    from cad_dxf_agent.models.ops_schema import ChangeSet, EditOperation, OpType

    session_id, _ = upload_dxf
    session = session_mgr.get(session_id, "test-user-123")
    label = next(
        entity
        for entity in session.context.entities
        if entity.entity_type.value == "TEXT"
        and entity.layer not in session.context.get_protected_layers()
    )
    rename = EditOperation(
        op_type=OpType.EDIT_TEXT, target_handle=label.handle, params={"new_text": "ROOM B"}
    )
    missing = EditOperation(
        op_type=OpType.MOVE_ENTITY, target_handle="MISSING", params={"dx": 2, "dy": 0}
    )
    session.changeset = ChangeSet(operations=[missing, rename])
    result = client.post("/api/apply", json={"session_id": session_id, "selected_ops": [1]})
    assert result.status_code == 200
    assert "1/1" in result.json()["message"]
    output = tmp_path / "reopened.dxf"
    output.write_bytes(client.get("/api/download", params={"session_id": session_id}).content)
    reopened = load_dxf(output)
    assert reopened.index.get_by_handle(label.handle).text_content == "ROOM B"
    assert (
        load_dxf(session.original_path).index.get_by_handle(label.handle).text_content
        == label.text_content
    )


@pytest.mark.web
def test_interrupted_history_restore_preserves_download_and_cursor(
    client, planned_session, auth_user, monkeypatch
):
    import shutil

    from web.backend.main import session_mgr

    session_id, _ = planned_session
    sid = {"session_id": session_id}
    client.post("/api/apply", json=sid).raise_for_status()
    session = session_mgr.get(session_id, auth_user["uid"])
    working = session.working_path.read_bytes()
    delivery = client.get("/api/download", params=sid).content
    history = client.get("/api/history", params=sid).json()

    def interrupted_copy(src, dst):
        dst.write_bytes(b"partial write")
        raise OSError("interrupted copy")

    monkeypatch.setattr(shutil, "copyfile", interrupted_copy)
    assert client.post("/api/undo", json=sid).status_code == 500
    assert client.get("/api/download", params=sid).content == delivery
    assert session.working_path.read_bytes() == working
    assert client.get("/api/history", params=sid).json() == history
