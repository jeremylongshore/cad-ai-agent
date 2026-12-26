"""Tests for POST /api/plan endpoint."""

from __future__ import annotations

import pytest


@pytest.mark.web
class TestPlan:
    def test_plan_valid_prompt(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/plan",
            json={"session_id": session_id, "prompt": "move the first line east 24 units"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "operations" in data
        assert isinstance(data["operations"], list)

    def test_plan_returns_validation(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/plan",
            json={"session_id": session_id, "prompt": "move column east"},
        )
        data = resp.json()
        v = data["validation"]
        assert "is_valid" in v
        assert "blockers" in v
        assert "warnings" in v

    def test_plan_returns_summary(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/plan",
            json={"session_id": session_id, "prompt": "delete a line"},
        )
        data = resp.json()
        assert "summary" in data
        assert isinstance(data["summary"], str)

    def test_plan_no_session(self, client):
        resp = client.post(
            "/api/plan",
            json={"session_id": "nonexistent000000", "prompt": "anything"},
        )
        assert resp.status_code == 404

    def test_plan_wrong_user(self, client, sample_dxf_bytes):
        """Upload as user A, then try to plan as user B."""
        from web.backend.main import app, get_user

        # Upload as user-A
        async def user_a():
            return {"uid": "user-A", "email": "a@test.com"}

        app.dependency_overrides[get_user] = user_a
        resp = client.post(
            "/api/upload",
            files={"file": ("test.dxf", sample_dxf_bytes, "application/octet-stream")},
        )
        sid = resp.json()["session_id"]

        # Plan as user-B
        async def user_b():
            return {"uid": "user-B", "email": "b@test.com"}

        app.dependency_overrides[get_user] = user_b
        resp = client.post(
            "/api/plan",
            json={"session_id": sid, "prompt": "move something"},
        )
        assert resp.status_code == 404

    def test_plan_no_file_loaded(self, client):
        """Create a session manually without uploading a file."""
        from web.backend.main import session_mgr

        session = session_mgr.create(user_id="test-user-123")
        resp = client.post(
            "/api/plan",
            json={"session_id": session.session_id, "prompt": "move something"},
        )
        assert resp.status_code == 400
        assert "No file loaded" in resp.json()["detail"]

    def test_plan_empty_prompt(self, client, upload_dxf):
        """Empty prompt still returns a valid response."""
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/plan",
            json={"session_id": session_id, "prompt": ""},
        )
        assert resp.status_code == 200

    def test_plan_requires_auth(self, unauth_client):
        resp = unauth_client.post(
            "/api/plan",
            json={"session_id": "anything", "prompt": "move"},
        )
        assert resp.status_code == 401


@pytest.mark.web
@pytest.mark.parametrize("endpoint", ["/api/plan", "/api/v2/prompt"])
def test_slow_planning_keeps_health_responsive_and_clear_ordered(
    client, upload_dxf, auth_user, monkeypatch, endpoint
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from web.backend.main import session_mgr

    from cad_dxf_agent.llm import planner

    session_id, _ = upload_dxf
    started, release = Event(), Event()
    run_planner = planner.run_planner

    def waiting_planner(**kwargs):
        started.set()
        if not release.wait(10):
            raise RuntimeError("Test did not release the planner")
        return run_planner(**kwargs)

    monkeypatch.setattr(planner, "run_planner", waiting_planner)
    session_body = {"session_id": session_id}
    with ThreadPoolExecutor(max_workers=3) as requests:
        plan = requests.submit(
            client.post, endpoint, json={**session_body, "prompt": "move entity A1 by 10,0"}
        )
        try:
            assert started.wait(5)
            clear = requests.submit(client.post, "/api/clear-history", json=session_body)
            health = requests.submit(client.get, "/api/health")
            assert health.result(timeout=3).status_code == 200
            with pytest.raises(TimeoutError):
                clear.result(timeout=0.1)
        finally:
            release.set()
        assert plan.result(timeout=5).status_code == 200
        assert clear.result(timeout=5).status_code == 200

    session = session_mgr.get(session_id, auth_user["uid"])
    assert session.conversation_history == []
    assert session.changeset is None
    assert session.edit_plan is None


@pytest.mark.web
@pytest.mark.parametrize("endpoint", ["/api/plan", "/api/v2/prompt"])
@pytest.mark.parametrize("failure", ["timeout", "unavailable"])
def test_planner_failure_is_actionable_and_the_session_can_plan_again(
    client, upload_dxf, monkeypatch, endpoint, failure
):
    from cad_dxf_agent.llm import planner
    from cad_dxf_agent.llm.errors import PlannerRetryExhaustedError, PlannerTimeoutError

    sid = {"session_id": upload_dxf[0]}
    body = {**sid, "prompt": "move the first line east"}
    expected_status = 504 if failure == "timeout" else 502

    def fail(**kwargs):
        if failure == "timeout":
            raise PlannerTimeoutError(12)
        raise PlannerRetryExhaustedError(2, ValueError("private endpoint diagnostics"))

    with monkeypatch.context() as patched:
        patched.setattr(planner, "run_planner", fail)
        response = client.post(endpoint, json=body)
    assert response.status_code == expected_status
    detail = response.json()["detail"]
    assert ("12s budget" if failure == "timeout" else "model endpoint") in detail
    assert "private endpoint diagnostics" not in detail
    assert client.post("/api/apply", json=sid).status_code == 400
    assert client.post(endpoint, json=body).status_code == 200


@pytest.mark.web
@pytest.mark.parametrize("endpoint", ["/api/plan", "/api/v2/prompt"])
def test_explicit_move_survives_unavailable_model_plugin(
    client, upload_dxf, sample_dxf, tmp_path, monkeypatch, endpoint
):
    import ezdxf

    from cad_dxf_agent.llm import planner

    monkeypatch.setattr(planner.settings, "llm_provider", "missing_cad_plugin:Provider")
    sid = {"session_id": upload_dxf[0]}
    line = ezdxf.readfile(sample_dxf).modelspace().query("LINE").first
    handle = line.dxf.handle
    prompt = f"move {handle} by (10, 5)"
    planned = client.post(endpoint, json={**sid, "prompt": prompt})
    planned.raise_for_status()
    client.post("/api/apply", json={**sid, "selected_ops": [0]}).raise_for_status()
    download = client.get("/api/dxf", params={**sid, "type": "edited"})
    download.raise_for_status()
    delivered = tmp_path / "offline-move.dxf"
    delivered.write_bytes(download.content)
    moved = ezdxf.readfile(delivered).entitydb[handle]
    assert moved.dxf.start == line.dxf.start + (10, 5, 0)
    assert moved.dxf.end == line.dxf.end + (10, 5, 0)


@pytest.mark.web
@pytest.mark.parametrize("endpoint", ["/api/plan", "/api/v2/prompt"])
def test_provider_exit_is_scoped_to_one_browser_request(client, upload_dxf, monkeypatch, endpoint):
    from cad_dxf_agent.llm import planner

    sid = {"session_id": upload_dxf[0]}
    request = {**sid, "prompt": "move the first line east"}
    client.post(endpoint, json=request).raise_for_status()

    def stopped(**kwargs):
        raise SystemExit("private plugin diagnostics")

    with monkeypatch.context() as patched:
        patched.setattr(planner, "get_provider", stopped)
        failed = client.post(endpoint, json=request)
    assert failed.status_code == 502
    assert "provider stopped" in failed.json()["detail"]
    assert "private plugin diagnostics" not in failed.text
    assert client.post("/api/apply", json=sid).status_code == 400
    client.get("/api/health").raise_for_status()
    client.post(endpoint, json=request).raise_for_status()


@pytest.mark.web
@pytest.mark.parametrize("endpoint", ["/api/plan", "/api/v2/prompt"])
def test_chat_budget_preserves_drawing_and_allows_next_edit(
    client, upload_dxf, monkeypatch, endpoint
):
    import httpx

    from cad_dxf_agent.settings import settings

    sid = {"session_id": upload_dxf[0]}
    body = {**sid, "prompt": "move the first line east"}
    client.post(endpoint, json=body).raise_for_status()
    with monkeypatch.context() as patched:
        patched.setattr(settings, "llm_provider", "chat-completions")
        patched.setattr(settings, "llm_base_url", "http://127.0.0.1:11434/v1")
        patched.setattr(settings, "llm_model", "fixture")
        patched.setattr(settings, "llm_job_output_tokens", 0)
        patched.setattr(httpx, "post", lambda *a, **kw: pytest.fail("no completion authorized"))
        failed = client.post(endpoint, json=body)
    assert failed.status_code == 422
    assert "CAD_LLM_JOB_OUTPUT_TOKENS" in failed.json()["detail"]
    assert client.post("/api/apply", json=sid).status_code == 400
    client.post(endpoint, json=body).raise_for_status()


@pytest.mark.web
@pytest.mark.parametrize("route", ["/api/plan", "/api/v2/prompt"])
def test_unresolved_named_rename_clears_previous_review(client, upload_dxf, auth_user, route):
    from web.backend.main import session_mgr

    sid, _ = upload_dxf
    session = session_mgr.get(sid, auth_user["uid"])
    handle = session.context.entities[0].handle
    before = session.original_path.read_bytes()
    previous = client.post(
        "/api/v2/prompt", json={"session_id": sid, "prompt": f"move {handle} by (1, 2)"}
    )
    assert previous.status_code == 200 and session.edit_plan
    plan_id = session.edit_plan.plan_id
    response = client.post(
        route, json={"session_id": sid, "prompt": "Rename label MISSING to ARCHIVE"}
    )
    assert response.status_code == 200
    data = response.json()
    assert not data["operations"] and "Select" in data["message"]
    if route == "/api/v2/prompt":
        assert data["response_type"] == "needs_clarification"
    assert session.changeset is None and session.edit_plan is None
    assert (
        client.post("/api/v2/apply", json={"session_id": sid, "plan_id": plan_id}).status_code
        == 400
    )
    assert session.original_path.read_bytes() == before


@pytest.mark.parametrize("endpoint", ["/api/plan", "/api/v2/prompt"])
@pytest.mark.parametrize(
    ("prompt", "family", "response_type", "fragment"),
    [
        ("Print this drawing", "unsupported", "unsupported_operation", "Printing"),
        (
            "Change the revision number to REV Z",
            "needs_clarification",
            "needs_clarification",
            "protected",
        ),
    ],
)
def test_refusal_invalidates_previous_proposal_without_calling_planner(
    client, upload_dxf, auth_user, monkeypatch, endpoint, prompt, family, response_type, fragment
):
    from web.backend.main import session_mgr

    sid, _ = upload_dxf
    session = session_mgr.get(sid, auth_user["uid"])
    before = session.original_path.read_bytes()
    previous = client.post(
        "/api/plan", json={"session_id": sid, "prompt": "move the first line east 24 units"}
    )
    assert previous.status_code == 200 and session.changeset is not None

    def unexpected_planner(**kwargs):
        pytest.fail("Refused requests must not reach the planner")

    monkeypatch.setattr("cad_dxf_agent.llm.planner.run_planner", unexpected_planner)
    response = client.post(endpoint, json={"session_id": sid, "prompt": prompt})
    assert response.status_code == 200
    body = response.json()
    assert fragment in body["message"]
    assert body["operations"] == []
    if endpoint == "/api/v2/prompt":
        assert body["task_family"] == family
        assert body["response_type"] == response_type
        assert body["audit"]["llm_time_ms"] is None
    else:
        assert body["validation"]["is_valid"] is False
    assert session.changeset is None and session.edit_plan is None
    assert session.edited_path is None and session.original_path.read_bytes() == before


@pytest.mark.web
@pytest.mark.parametrize("route", ["/api/plan", "/api/v2/prompt"])
@pytest.mark.parametrize("failure", ["zero", "insufficient", "breach"])
def test_cost_limit_blocks_and_recovers_without_pending_edit(
    client, upload_dxf, monkeypatch, route, failure
):
    import httpx

    from cad_dxf_agent.llm.cost import CostPolicy
    from cad_dxf_agent.settings import settings

    sid = {"session_id": upload_dxf[0]}
    request = {**sid, "prompt": "Move the first line east"}
    client.post(route, json=request).raise_for_status()
    monkeypatch.setattr(settings, "llm_provider", "chat-completions")
    monkeypatch.setattr(settings, "llm_base_url", "http://127.0.0.1:11434/v1")
    monkeypatch.setattr(settings, "llm_model", "fixture")
    monkeypatch.setattr(settings, "llm_api_key", "private-test-key")
    monkeypatch.setenv("CAD_LLM_JOB_MAX_USD", "0")
    zero = CostPolicy.from_env()
    monkeypatch.setenv("CAD_LLM_JOB_MAX_USD", "0.000110")
    monkeypatch.setenv("CAD_LLM_ENDPOINT_MAX_INPUT_TOKENS", "100")
    monkeypatch.setenv("CAD_LLM_INPUT_USD_PER_MILLION", "1")
    monkeypatch.setenv("CAD_LLM_OUTPUT_USD_PER_MILLION", "2")
    policy = CostPolicy.from_env()
    monkeypatch.setenv("CAD_LLM_JOB_MAX_USD", "0.000101")
    insufficient = CostPolicy.from_env()
    policies = {"zero": zero, "insufficient": insufficient, "breach": policy}
    monkeypatch.setattr(settings, "llm_cost_policy", policies[failure])
    calls = []

    def completion(*args, **kwargs):
        calls.append(kwargs["json"]["max_tokens"])
        tokens = 101 if failure == "breach" and len(calls) == 1 else 30
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": {"content": '{"operations":[]}'}}],
                "usage": {"prompt_tokens": tokens, "completion_tokens": 4},
            },
        )

    monkeypatch.setattr(httpx, "post", completion)
    failed = client.post(route, json=request)
    assert failed.status_code == (502 if failure == "breach" else 422)
    assert "private-test-key" not in failed.text
    assert calls == ([5] if failure == "breach" else [])
    assert client.post("/api/apply", json=sid).status_code == 400
    monkeypatch.setattr(settings, "llm_cost_policy", policy)
    fresh = client.post(route, json=request)
    fresh.raise_for_status()
    assert "private-test-key" not in fresh.text
    result = fresh.json()
    usage = result.get("audit", result)["token_usage"]
    assert usage["cost_upper_bound_usd"] == "0.000038"
    assert usage["cost_limit_usd"] == "0.00011"
    assert calls == ([5, 5] if failure == "breach" else [5])
