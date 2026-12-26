"""Stopping an edit must not let a late response mutate the next review."""

from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore, Event
from time import monotonic, sleep
from unittest.mock import Mock
from uuid import uuid4

import ezdxf
import pytest

from cad_dxf_agent.llm import planner
from cad_dxf_agent.models.ops_schema import ChangeSet

pytestmark = pytest.mark.web


@pytest.mark.parametrize("endpoint", ["/api/plan", "/api/v2/prompt"])
@pytest.mark.parametrize("outcome", ["reply", "error"])
def test_stop_during_provider_call(
    client, upload_dxf, sample_dxf, auth_user, monkeypatch, endpoint, outcome
):
    from web.backend.main import session_mgr

    sid = {"session_id": upload_dxf[0]}
    session = session_mgr.get(upload_dxf[0], auth_user["uid"])
    original = session.original_path.read_bytes()
    started, release = Event(), Event()
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(planner, "_provider_slots", slots)
    monkeypatch.setattr(planner.settings, "planner_max_retries", 3)
    monkeypatch.setattr(planner.settings, "planner_retry_delay", 0)

    def late(prompt, *_):
        started.set()
        assert release.wait(15)
        if outcome == "error":
            raise RuntimeError("late provider failure")
        return ChangeSet(prompt=prompt, message="obsolete reply")

    provider = Mock()
    provider.name = "delayed"
    provider.plan.side_effect = late
    monkeypatch.setattr(planner, "get_provider", lambda **_: provider)
    key = dict(**sid, planning_id=str(uuid4()))
    request = dict(**key, prompt="move the first line east")
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(client.post, endpoint, json=request)
        try:
            assert started.wait(5)
            assert client.post(endpoint, json=request).status_code == 409
            stale = dict(**sid, planning_id=str(uuid4()))
            assert client.post("/api/plan/cancel", json=stale).json() == {"cancelled": False}
            other = session_mgr.create(user_id="someone-else")
            foreign = dict(key, session_id=other.session_id)
            assert client.post("/api/plan/cancel", json=foreign).status_code == 404
            assert not pending.done()
            assert client.post("/api/plan/cancel", json=key).json() == {"cancelled": True}
            result = pending.result(timeout=3)
            assert result.status_code == 409
            assert result.json()["detail"]["code"] == "planning_cancelled"
            assert session.planning_jobs == {}
            assert session.conversation_history == []
            assert client.post("/api/apply", json=sid).status_code == 400
            assert client.post("/api/v2/preview", json=sid).status_code == 400
            assert not slots.acquire(blocking=False)
            line = ezdxf.readfile(sample_dxf).modelspace().query("LINE").first
            prompt = f"move {line.dxf.handle} by (10, 5)"
            followup = dict(**sid, planning_id=str(uuid4()), prompt=prompt)
            assert client.post(endpoint, json=followup).status_code == 200
            current = session.changeset
            assert current is not None
        finally:
            release.set()

    assert slots.acquire(timeout=3)
    slots.release()
    assert client.post("/api/plan/cancel", json=key).json() == {"cancelled": False}
    assert session.changeset is current
    assert [entry["text"] for entry in session.conversation_history[::2]] == [prompt]
    assert session.original_path.read_bytes() == original
    assert session.edited_path is None
    provider.plan.assert_called_once()


def test_cancel_queued_edit_does_not_cancel_the_lock_owner(
    client, upload_dxf, auth_user, monkeypatch
):
    from web.backend.main import session_mgr

    session = session_mgr.get(upload_dxf[0], auth_user["uid"])
    entered, release = Event(), Event()

    def waiting(**kwargs):
        entered.set()
        assert release.wait(10)
        return ChangeSet(prompt=kwargs["prompt"])

    run = Mock(side_effect=waiting)
    monkeypatch.setattr(planner, "run_planner", run)
    body = {"session_id": session.session_id, "prompt": "move the first line east"}
    first, second = uuid4(), uuid4()
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(client.post, "/api/plan", json=dict(body, planning_id=str(first)))
        try:
            assert entered.wait(3)
            queued = pool.submit(
                client.post, "/api/v2/prompt", json=dict(body, planning_id=str(second))
            )
            deadline = monotonic() + 3
            while second not in session.planning_jobs and monotonic() < deadline:
                sleep(0.01)
            assert second in session.planning_jobs
            stop = {"session_id": session.session_id, "planning_id": str(second)}
            assert client.post("/api/plan/cancel", json=stop).json() == {"cancelled": True}
            assert queued.result(timeout=3).status_code == 409
            assert list(session.planning_jobs) == [first]
            assert not pending.done()
        finally:
            release.set()
        assert pending.result(timeout=3).status_code == 200
    assert session.planning_jobs == {}
    run.assert_called_once()
    assert session.changeset.prompt == body["prompt"]


def test_cancel_needs_auth(unauth_client):
    response = unauth_client.post(
        "/api/plan/cancel", json={"session_id": "unknown", "planning_id": str(uuid4())}
    )
    assert response.status_code == 401
