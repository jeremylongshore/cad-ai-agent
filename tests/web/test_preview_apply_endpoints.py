"""Tests for v2 preview/approve/apply endpoints (EPIC-CAD-08).

Uses shared fixtures from conftest.py (client, upload_dxf, etc.)
"""

from __future__ import annotations

import asyncio
import hashlib

import ezdxf
import httpx
import pytest


@pytest.fixture
def uploaded_session(client, tmp_path):
    """Upload a DXF with known entities and return session_id."""
    doc = ezdxf.new(dxfversion="R2018")
    msp = doc.modelspace()
    doc.layers.add("STRUCTURAL", color=1)
    doc.layers.add("NOTES", color=3)
    msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "STRUCTURAL"})
    msp.add_text(
        "Test Label",
        dxfattribs={"layer": "NOTES", "height": 2.5, "insert": (10, 10)},
    )
    block = doc.blocks.new("COLUMN_MARK")
    block.add_circle((0, 0), radius=2)
    msp.add_blockref("COLUMN_MARK", insert=(50, 50), dxfattribs={"layer": "STRUCTURAL"})

    dxf_path = tmp_path / "test.dxf"
    doc.saveas(str(dxf_path))

    with open(dxf_path, "rb") as f:
        files = {"file": ("test.dxf", f, "application/octet-stream")}
        resp = client.post("/api/upload", files=files)
    assert resp.status_code == 200
    return resp.json()["session_id"]


@pytest.fixture
def session_with_plan(client, uploaded_session):
    """Send a prompt to create an edit plan in the session."""
    resp = client.post(
        "/api/v2/prompt",
        json={"session_id": uploaded_session, "prompt": "move the line 10 units right"},
    )
    assert resp.status_code == 200
    return uploaded_session


# --- Preview endpoint tests ---


def test_preview_invalid_session(client):
    resp = client.post("/api/v2/preview", json={"session_id": "nonexistent"})
    assert resp.status_code == 404


def test_preview_no_plan(client, uploaded_session):
    resp = client.post("/api/v2/preview", json={"session_id": uploaded_session})
    assert resp.status_code == 400
    assert "No edit plan" in resp.json()["detail"]


def test_preview_returns_structured_preview(client, session_with_plan):
    resp = client.post("/api/v2/preview", json={"session_id": session_with_plan})
    assert resp.status_code == 200
    data = resp.json()
    assert data["response_type"] == "preview_edit"
    assert data["task_family"] == "edit_plan"
    assert "data" in data
    assert "preview_id" in data["data"]
    assert "total_actions" in data["data"]


# --- Approve endpoint tests ---


def test_approve_invalid_session(client):
    resp = client.post(
        "/api/v2/approve",
        json={"session_id": "nonexistent", "plan_id": "abc", "approved": True},
    )
    assert resp.status_code == 404


def test_approve_no_plan(client, uploaded_session):
    resp = client.post(
        "/api/v2/approve",
        json={"session_id": uploaded_session, "plan_id": "abc", "approved": True},
    )
    assert resp.status_code == 400


def test_approve_plan_id_mismatch(client, session_with_plan):
    resp = client.post(
        "/api/v2/approve",
        json={"session_id": session_with_plan, "plan_id": "wrong_id", "approved": True},
    )
    assert resp.status_code == 400
    assert "mismatch" in resp.json()["detail"].lower()


def test_approve_records_decision(client, session_with_plan):
    # Get plan_id from preview
    preview_resp = client.post("/api/v2/preview", json={"session_id": session_with_plan})
    plan_id = preview_resp.json()["data"]["plan_id"]

    resp = client.post(
        "/api/v2/approve",
        json={
            "session_id": session_with_plan,
            "plan_id": plan_id,
            "approved": True,
            "notes": "Looks good",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["approved"] is True
    assert data["plan_id"] == plan_id
    assert data["event_type"] == "approval_granted"


def test_approve_rejection(client, session_with_plan):
    preview_resp = client.post("/api/v2/preview", json={"session_id": session_with_plan})
    plan_id = preview_resp.json()["data"]["plan_id"]

    resp = client.post(
        "/api/v2/approve",
        json={"session_id": session_with_plan, "plan_id": plan_id, "approved": False},
    )
    assert resp.status_code == 200
    assert resp.json()["event_type"] == "approval_rejected"


# --- Apply endpoint tests ---


def test_apply_invalid_session(client):
    resp = client.post("/api/v2/apply", json={"session_id": "nonexistent"})
    assert resp.status_code == 404


def test_apply_no_plan(client, uploaded_session):
    resp = client.post("/api/v2/apply", json={"session_id": uploaded_session})
    assert resp.status_code == 400


def test_apply_without_approval_rejected(client, session_with_plan):
    """Apply without prior approval → rejected (plan requires approval by default)."""
    resp = client.post("/api/v2/apply", json={"session_id": session_with_plan})
    assert resp.status_code == 200
    data = resp.json()
    assert data["data"]["status"] == "rejected"


def test_apply_with_approval_succeeds(client, session_with_plan):
    """Full flow: preview → approve → apply."""
    preview_resp = client.post("/api/v2/preview", json={"session_id": session_with_plan})
    plan_id = preview_resp.json()["data"]["plan_id"]

    client.post(
        "/api/v2/approve",
        json={"session_id": session_with_plan, "plan_id": plan_id, "approved": True},
    )

    resp = client.post("/api/v2/apply", json={"session_id": session_with_plan})
    assert resp.status_code == 200
    data = resp.json()
    assert data["response_type"] == "applied_edit"
    assert data["task_family"] == "apply_edit"
    assert data["data"]["status"] in ("success", "partial", "failed", "rejected")


def test_apply_response_format(client, session_with_plan):
    """Verify response includes expected fields."""
    preview_resp = client.post("/api/v2/preview", json={"session_id": session_with_plan})
    plan_id = preview_resp.json()["data"]["plan_id"]

    client.post(
        "/api/v2/approve",
        json={"session_id": session_with_plan, "plan_id": plan_id, "approved": True},
    )

    resp = client.post("/api/v2/apply", json={"session_id": session_with_plan})
    data = resp.json()

    assert "message" in data
    assert "operations" in data
    assert "data" in data
    assert "apply_id" in data["data"]
    assert "success_count" in data["data"]
    assert "failure_count" in data["data"]


# --- Integration flow tests ---


def test_preview_then_apply_full_flow(client, session_with_plan):
    """Integration: preview → approve → apply → correct response types."""
    preview_resp = client.post("/api/v2/preview", json={"session_id": session_with_plan})
    assert preview_resp.status_code == 200
    assert preview_resp.json()["response_type"] == "preview_edit"

    plan_id = preview_resp.json()["data"]["plan_id"]
    assert plan_id is not None

    approve_resp = client.post(
        "/api/v2/approve",
        json={"session_id": session_with_plan, "plan_id": plan_id, "approved": True},
    )
    assert approve_resp.status_code == 200

    apply_resp = client.post("/api/v2/apply", json={"session_id": session_with_plan})
    assert apply_resp.status_code == 200
    assert apply_resp.json()["response_type"] == "applied_edit"


def test_preview_after_rejection_still_works(client, session_with_plan):
    """Can re-preview after rejecting."""
    preview_resp = client.post("/api/v2/preview", json={"session_id": session_with_plan})
    plan_id = preview_resp.json()["data"]["plan_id"]

    client.post(
        "/api/v2/approve",
        json={"session_id": session_with_plan, "plan_id": plan_id, "approved": False},
    )

    preview_resp2 = client.post("/api/v2/preview", json={"session_id": session_with_plan})
    assert preview_resp2.status_code == 200


def test_reviewed_operations_are_the_operations_in_the_delivered_dxf(
    client, uploaded_session, tmp_path, monkeypatch, auth_user
):
    from web.backend.main import session_mgr

    from cad_dxf_agent.llm import planner
    from cad_dxf_agent.models.ops_schema import ChangeSet, EditOperation, OpType

    session = session_mgr.get(uploaded_session, "test-user-123")
    source = session.original_path.read_bytes()
    drawing = ezdxf.readfile(session.original_path)
    line = drawing.modelspace().query("LINE").first.dxf.handle
    label = drawing.modelspace().query("TEXT").first.dxf.handle
    control = drawing.modelspace().query("INSERT").first.dxf.handle
    edits = [
        EditOperation(
            op_type=OpType.EDIT_TEXT, target_handle=label, params={"new_text": "ARCHIVE"}
        ),
        EditOperation(op_type=OpType.ROTATE_ENTITY, target_handle=line, params={"angle": 90}),
        EditOperation(
            op_type=OpType.ADD_LINE,
            target_space="Layout1",
            target_layer="NOTES",
            params={"start": {"x": 1, "y": 2}, "end": {"x": 3, "y": 4}},
        ),
    ]
    monkeypatch.setattr(
        planner, "run_planner", lambda **kw: ChangeSet(operations=edits, prompt=kw["prompt"])
    )
    sid = {"session_id": uploaded_session}
    proposed = client.post(
        "/api/v2/prompt", json={**sid, "prompt": "move the line and revise the labels"}
    ).json()
    assert proposed["validation"]["is_valid"]
    preview = client.post("/api/v2/preview", json=sid).json()
    plan_id = preview["data"]["plan_id"]
    for op, shown, reviewed in zip(
        edits, proposed["operations"], preview["operations"], strict=True
    ):
        assert op.op_type.value == shown["op_type"] == reviewed["action_type"]
        for field in ("target_handle", "target_space", "params"):
            assert getattr(op, field) == shown[field] == reviewed[field]
    assert preview["operations"][0]["before_state"]["text"] == "Test Label"
    reviewed_plan = {**sid, "plan_id": plan_id}
    decision = {**reviewed_plan, "approved": True, "notes": "Checked the handles"}
    first_approval = client.post("/api/v2/approve", json=decision)
    first_approval.raise_for_status()
    assert client.post("/api/v2/approve", json=decision).json() == first_approval.json()
    applied = client.post("/api/v2/apply", json=reviewed_plan)
    applied.raise_for_status()
    with monkeypatch.context() as foreign:
        foreign.setitem(auth_user, "uid", "other-user")
        assert client.post("/api/v2/apply", json=reviewed_plan).status_code == 404
        assert client.post("/api/v2/approve", json=decision).status_code == 404
    assert client.post("/api/v2/apply", json=reviewed_plan).json() == applied.json()
    assert client.post("/api/v2/approve", json=decision).json() == first_approval.json()
    assert client.post("/api/v2/approve", json={**decision, "approved": False}).status_code == 409
    assert client.post("/api/v2/apply", json=sid).status_code == 400
    events = [event["event_type"] for event in session.audit_events]
    assert events.count("approval_granted") == events.count("apply_executed") == 1
    result = applied.json()["data"]
    assert result["approval"]["notes"] == decision["notes"]
    assert result["approval"]["approved_by"] == "test-user-123"
    assert result["source_sha256"] == hashlib.sha256(source).hexdigest()
    assert (result["status"], result["success_count"], result["plan_id"], result["preview_id"]) == (
        "success",
        3,
        plan_id,
        preview["data"]["preview_id"],
    )
    out = tmp_path / "approved.dxf"
    out.write_bytes(client.get("/api/download", params=sid).content)
    reopened = ezdxf.readfile(out)
    assert reopened.entitydb[label].dxf.text == "ARCHIVE"
    assert tuple(reopened.entitydb[line].dxf.end) == pytest.approx((0, 100, 0))
    (added,) = reopened.layouts.get("Layout1").query("LINE")
    assert (tuple(added.dxf.start), tuple(added.dxf.end)) == ((1, 2, 0), (3, 4, 0))
    assert reopened.entitydb[control].dxf.insert == drawing.entitydb[control].dxf.insert
    assert session.original_path.read_bytes() == source
    assert result["output_sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
    session.working_path.write_bytes(source)
    assert client.post("/api/v2/apply", json=reviewed_plan).status_code == 409
    session.working_path.write_bytes(out.read_bytes())
    assert client.post("/api/undo", json=sid).json()["undone"]
    assert not session.edit_history.can_undo
    assert client.post("/api/v2/apply", json=reviewed_plan).status_code == 400


@pytest.fixture
def approved_text_plan(client, uploaded_session):
    from web.backend import main

    session = main.session_mgr.get(uploaded_session, "test-user-123")
    handle = ezdxf.readfile(session.original_path).modelspace().query("TEXT").first.dxf.handle
    sid = {"session_id": uploaded_session}
    prompt = f"Change text of {handle} to 'ARCHIVE'"
    client.post("/api/v2/prompt", json={**sid, "prompt": prompt}).raise_for_status()
    plan_id = client.post("/api/v2/preview", json=sid).json()["data"]["plan_id"]
    plan = {**sid, "plan_id": plan_id}
    client.post("/api/v2/approve", json={**plan, "approved": True}).raise_for_status()
    return session, plan


def test_retry_after_dxf_publication_fails(approved_text_plan, client, monkeypatch):
    from web.backend import main

    session, plan = approved_text_plan
    original = session.working_path.read_bytes()

    def fail_publication(*args):
        raise OSError("Staged DXF is unavailable")

    with monkeypatch.context() as failed:
        failed.setattr(main, "_activate_edited_drawing", fail_publication)
        result = client.post("/api/v2/apply", json=plan).json()["data"]
    assert result["status"] == "failed"
    assert not result["output_path"]
    assert not session.edit_history.can_undo
    assert session.working_path.read_bytes() == original
    recovered = client.post("/api/v2/apply", json=plan).json()["data"]
    assert recovered["status"] == "success"
    assert recovered["apply_id"] != result["apply_id"]
    assert session.edit_history.cursor == 0


@pytest.mark.asyncio
async def test_simultaneous_apply_retries_publish_one_library_revision(
    approved_text_plan, monkeypatch
):
    from web.backend import main

    session, plan = approved_text_plan
    session.document_id = "library-drawing"
    saving, retry_arrived, resume = asyncio.Event(), asyncio.Event(), asyncio.Event()
    session_lock = main.session_mgr.session_lock

    def observe_retry(session_id):
        if saving.is_set():
            retry_arrived.set()
        return session_lock(session_id)

    monkeypatch.setattr(main.session_mgr, "session_lock", observe_retry)
    saves = []

    async def save(current, actor):
        saves.append((current.document_id, actor))
        saving.set()
        await resume.wait()
        return False

    monkeypatch.setattr(main, "_save_work_progress", save)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://test"
    ) as api:
        first = asyncio.create_task(api.post("/api/v2/apply", json=plan))
        try:
            await asyncio.wait_for(saving.wait(), timeout=5)
            second = asyncio.create_task(api.post("/api/v2/apply", json=plan))
            await asyncio.wait_for(retry_arrived.wait(), timeout=5)
        finally:
            resume.set()
        first_result, retry_result = await asyncio.gather(first, second)
    first_result.raise_for_status()
    assert first_result.json() == retry_result.json()
    assert first_result.json()["data"]["status"] == "success"
    assert "Library save failed" in first_result.json()["data"]["warnings"][-1]
    assert saves == [("library-drawing", "test-user-123")]
    assert session.edit_history.cursor == 0


@pytest.mark.parametrize("path", ["/api/plan", "/api/v2/prompt"])
def test_failed_replan_clears_previous_approval_and_legacy_edits(
    client, session_with_plan, monkeypatch, path
):
    from cad_dxf_agent.llm import planner

    sid = {"session_id": session_with_plan}
    plan_id = client.post("/api/v2/preview", json=sid).json()["data"]["plan_id"]
    assert (
        client.post(
            "/api/v2/approve", json={**sid, "plan_id": plan_id, "approved": True}
        ).status_code
        == 200
    )

    def unavailable(*args, **kwargs):
        raise ValueError("Synthetic planner offline")

    monkeypatch.setattr(planner, "run_planner", unavailable)
    assert client.post(path, json={**sid, "prompt": "move the first line"}).status_code == 500
    for route in ("/api/v2/apply", "/api/v2/preview", "/api/apply"):
        assert client.post(route, json=sid).status_code == 400


def test_replaced_plan_or_changed_source_preserves_previous_download(client, session_with_plan):
    from web.backend.main import session_mgr

    sid = {"session_id": session_with_plan}
    previous = client.post("/api/v2/preview", json=sid).json()["data"]["plan_id"]
    client.post(
        "/api/v2/approve", json={**sid, "plan_id": previous, "approved": True}
    ).raise_for_status()
    assert (
        client.post("/api/v2/apply", json={**sid, "plan_id": previous}).json()["data"]["status"]
        == "success"
    )
    delivered = client.get("/api/download", params=sid).content
    client.post(
        "/api/v2/prompt", json={**sid, "prompt": "move the first line east"}
    ).raise_for_status()
    current = client.post("/api/v2/preview", json=sid).json()["data"]["plan_id"]
    assert current != previous
    assert client.post("/api/v2/apply", json={**sid, "plan_id": previous}).status_code == 409
    assert (
        client.post("/api/v2/apply", json={**sid, "plan_id": current}).json()["data"]["status"]
        == "rejected"
    )
    client.post(
        "/api/v2/approve", json={**sid, "plan_id": current, "approved": True}
    ).raise_for_status()
    session = session_mgr.get(session_with_plan, "test-user-123")
    replacement = ezdxf.readfile(session.working_path)
    replacement.modelspace().add_line((0, 0), (1, 1))
    replacement.saveas(session.working_path)
    assert (
        client.post("/api/v2/apply", json={**sid, "plan_id": current}).json()["data"]["status"]
        == "rejected"
    )
    assert client.get("/api/download", params=sid).content == delivered


def test_changing_the_preview_selection_requires_approval_for_that_subset(
    client, uploaded_session, monkeypatch, tmp_path
):
    from web.backend.main import session_mgr

    from cad_dxf_agent.llm import planner
    from cad_dxf_agent.models.ops_schema import ChangeSet, EditOperation, OpType

    sid = {"session_id": uploaded_session}
    session = session_mgr.get(uploaded_session, "test-user-123")
    drawing = ezdxf.readfile(session.original_path)
    label = drawing.modelspace().query("TEXT").first.dxf.handle
    line = drawing.modelspace().query("LINE").first.dxf.handle
    edits = [
        EditOperation(
            op_type=OpType.EDIT_TEXT, target_handle=label, params={"new_text": "ARCHIVE"}
        ),
        EditOperation(op_type=OpType.ROTATE_ENTITY, target_handle=line, params={"angle": 90}),
    ]
    monkeypatch.setattr(
        planner, "run_planner", lambda **kw: ChangeSet(operations=edits, prompt=kw["prompt"])
    )
    client.post("/api/v2/prompt", json={**sid, "prompt": "move the label"}).raise_for_status()
    whole = client.post("/api/v2/preview", json=sid).json()["data"]["plan_id"]
    client.post(
        "/api/v2/approve", json={**sid, "plan_id": whole, "approved": True}
    ).raise_for_status()
    selected = client.post("/api/v2/preview", json={**sid, "selected_ops": [0]}).json()
    assert len(selected["operations"]) == 1
    current = selected["data"]["plan_id"]
    assert current != whole
    assert client.post("/api/v2/apply", json={**sid, "plan_id": whole}).status_code == 409
    assert (
        client.post("/api/v2/apply", json={**sid, "plan_id": current}).json()["data"]["status"]
        == "rejected"
    )
    client.post(
        "/api/v2/approve", json={**sid, "plan_id": current, "approved": True}
    ).raise_for_status()
    applied = client.post("/api/v2/apply", json={**sid, "plan_id": current}).json()["data"]
    assert (applied["status"], applied["success_count"]) == ("success", 1)
    out = tmp_path / "subset.dxf"
    out.write_bytes(client.get("/api/download", params=sid).content)
    result = ezdxf.readfile(out)
    assert result.entitydb[label].dxf.text == "ARCHIVE"
    assert result.entitydb[line].dxf.end == drawing.entitydb[line].dxf.end


@pytest.mark.parametrize("structured_first", [True, False])
def test_successive_edits_and_history_use_the_active_drawing(client, tmp_path, structured_first):
    doc = ezdxf.new()
    handles = [doc.modelspace().add_text(text).dxf.handle for text in ("STORE", "OFFICE")]
    source = tmp_path / "rooms.dxf"
    doc.saveas(source)
    uploaded = source.read_bytes()
    session = client.post("/api/upload", files={"file": ("rooms.dxf", uploaded)}).json()
    sid = {"session_id": session["session_id"]}

    def preview(handle, new_text):
        prompt = f"Change text of {handle} to '{new_text}'"
        client.post("/api/v2/prompt", json={**sid, "prompt": prompt}).raise_for_status()
        return client.post("/api/v2/preview", json=sid).json()

    def rename(structured, handle, before, after):
        if structured:
            result = preview(handle, after)
            assert result["operations"][0]["before_state"]["text"] == before
            plan = {**sid, "plan_id": result["data"]["plan_id"]}
            client.post("/api/v2/approve", json={**plan, "approved": True}).raise_for_status()
            assert client.post("/api/v2/apply", json=plan).json()["data"]["status"] == "success"
        else:
            prompt = f"Change text of {handle} to '{after}'"
            client.post("/api/plan", json={**sid, "prompt": prompt}).raise_for_status()
            assert client.post("/api/apply", json=sid).json()["results"][0]["success"]
        assert client.post("/api/apply", json=sid).status_code == 400

    def labels():
        delivery = tmp_path / "download.dxf"
        response = client.get("/api/download", params=sid)
        response.raise_for_status()
        delivery.write_bytes(response.content)
        drawing = ezdxf.readfile(delivery)
        return [drawing.entitydb[handle].dxf.text for handle in handles]

    rename(structured_first, handles[0], "STORE", "ARCHIVE")
    rename(not structured_first, handles[1], "OFFICE", "LOBBY")
    assert labels() == ["ARCHIVE", "LOBBY"]
    assert client.post("/api/undo", json=sid).json()["undone"]
    assert labels() == ["ARCHIVE", "OFFICE"]
    assert preview(handles[1], "LAB")["operations"][0]["before_state"]["text"] == "OFFICE"
    assert client.post("/api/redo", json=sid).json()["redone"]
    assert labels() == ["ARCHIVE", "LOBBY"]
    assert preview(handles[1], "LAB")["operations"][0]["before_state"]["text"] == "LOBBY"
    assert client.get("/api/dxf", params={**sid, "type": "original"}).content == uploaded


def test_failed_native_rehearsal_blocks_approval_and_recovers_on_new_selection(
    client, upload_dxf, auth_user, monkeypatch
):
    from web.backend.main import session_mgr

    from cad_dxf_agent.core.edit_engine import EditEngine
    from cad_dxf_agent.models.ops_schema import AppliedChange

    sid = {"session_id": upload_dxf[0]}
    session = session_mgr.get(sid["session_id"], auth_user["uid"])
    handle = session.context.entities[0].handle
    prompt = f"move {handle} by (2,1) then move {handle} by (5,1)"
    client.post("/api/v2/prompt", json={**sid, "prompt": prompt}).raise_for_status()
    preview = client.post("/api/v2/preview", json=sid).json()
    pid = preview["data"]["plan_id"]
    client.post(
        "/api/v2/approve", json={**sid, "plan_id": pid, "approved": True}
    ).raise_for_status()
    move = EditEngine._apply_move

    def fail_second(engine, op):
        if op.params["dx"] == 5:
            return AppliedChange(operation=op, success=False, description="Native move failed")
        return move(engine, op)

    monkeypatch.setattr(EditEngine, "_apply_move", fail_second)
    for _ in range(2):
        blocked = client.post("/api/v2/preview", json=sid).json()
        assert blocked["data"]["status"] == "blocked"
        assert blocked["operations"][1]["after_state"] == {}
        assert blocked["operations"][1]["blockers"] == ["Native move failed"]
    assert session.edit_approval is None
    assert (
        client.post("/api/v2/approve", json={**sid, "plan_id": pid, "approved": True}).status_code
        == 409
    )
    assert client.post("/api/v2/apply", json={**sid, "plan_id": pid}).status_code == 409
    assert client.get("/api/download", params=sid).status_code == 404
    recovered = client.post("/api/v2/preview", json={**sid, "selected_ops": [0]}).json()
    assert recovered["data"]["status"] == "ready" and recovered["data"]["plan_id"] != pid


def test_preview_keeps_health_responsive_and_same_session_clear_ordered(
    client, upload_dxf, auth_user, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from web.backend.main import session_mgr

    from cad_dxf_agent.core.preview_builder import EditPreviewBuilder

    sid = {"session_id": upload_dxf[0]}
    session = session_mgr.get(sid["session_id"], auth_user["uid"])
    handle = session.context.entities[0].handle
    client.post(
        "/api/v2/prompt", json={**sid, "prompt": f"move {handle} by (3,2)"}
    ).raise_for_status()
    build = EditPreviewBuilder.build
    entered, release = Event(), Event()

    def wait_during_rehearsal(builder, plan, **kwargs):
        entered.set()
        assert release.wait(10)
        return build(builder, plan, **kwargs)

    monkeypatch.setattr(EditPreviewBuilder, "build", wait_during_rehearsal)
    with ThreadPoolExecutor(max_workers=3) as requests:
        preview = requests.submit(client.post, "/api/v2/preview", json=sid)
        try:
            assert entered.wait(4)
            clear = requests.submit(client.post, "/api/clear-history", json=sid)
            health = requests.submit(client.get, "/api/health")
            assert health.result(timeout=3).status_code == 200
            assert not clear.done()
        finally:
            release.set()
        assert preview.result(timeout=5).json()["data"]["status"] == "ready"
        clear.result(timeout=5).raise_for_status()
    assert session.edit_plan is None and session.edit_preview is None
