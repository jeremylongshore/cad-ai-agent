"""Opt-in capture must not replace the production planner totals or expose a drawing."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Event
from unittest.mock import Mock

import httpx
import pytest

from cad_dxf_agent.llm.attempts import Ledger, capture_attempts
from cad_dxf_agent.llm.errors import (
    PlannerRetryExhaustedError,
    PlannerTimeoutError,
    PlannerUsageError,
)
from cad_dxf_agent.llm.planner import run_planner
from cad_dxf_agent.settings import CostPolicy, settings

PROMPT = "Redesign the private office entrance"


@pytest.fixture
def send(monkeypatch):
    for name, value in dict(
        llm_provider="chat-completions",
        llm_base_url="http://127.0.0.1:9/v1",
        llm_api_key="private-secret",
        llm_model="model-alias",
        llm_max_output_tokens=100,
        llm_job_output_tokens=400,
        llm_cost_policy=None,
        planner_max_retries=2,
        planner_retry_delay=0,
        planner_max_validation_retries=2,
        planner_timeout=10,
    ).items():
        monkeypatch.setattr(settings, name, value)
    post = Mock()
    monkeypatch.setattr(httpx, "post", post)
    return post


def reply(number=1, ops=None, usage=None, code=200):
    content = json.dumps({"operations": ops or [], "message": "private reply"})
    return httpx.Response(
        code,
        headers={"x-request-id": f"provider-{number}"},
        json={
            "model": "snapshot-A",
            "id": f"reply-{number}",
            "usage": usage,
            "choices": [{"finish_reason": "stop", "message": {"content": content}}],
        },
    )


def test_job_chain_across_server_retry_and_corrected_proposal(send, sample_context, rule_config):
    counts = {
        "prompt_tokens": 100,
        "completion_tokens": 10,
        "total_tokens": 110,
        "prompt_tokens_details": {"cached_tokens": 60},
        "completion_tokens_details": {"reasoning_tokens": 4},
    }
    send.side_effect = [
        reply(1, usage={"prompt_tokens": 0, "completion_tokens": 0}, code=503),
        reply(2, [{"op_type": "delete_entity", "target_handle": "private-handle"}], counts),
        reply(3, usage=counts),
        reply(4, usage={"prompt_tokens": 0}),
    ]
    with capture_attempts("synthetic") as journal:
        result = run_planner(
            PROMPT,
            {"file_path": "/private/site.dxf"},
            context=sample_context,
            rule_config=rule_config,
        )
        run_planner(PROMPT, {})
    ledger = journal.ledger()
    assert ledger == Ledger.model_validate_json(ledger.model_dump_json())
    first, second, third, fourth = ledger.attempts
    assert len({r.request for r in ledger.attempts}) == 4
    assert [r.kind for r in ledger.attempts] == ["initial", "retry", "correction", "initial"]
    assert [r.outcome for r in ledger.attempts] == [
        "http_error",
        "validation_rejected",
        "success",
        "success",
    ]
    assert first.status == 503 and first.tokens == {"input": 0, "output": 0}
    assert first.job == second.job == third.job and first.job != fourth.job
    assert first.parent is fourth.parent is None
    assert second.parent == first.request and third.parent == second.request
    assert third.tokens == dict(input=100, cached=60, output=10, total=110, reasoning=4)
    assert fourth.tokens == {"input": 0} and not fourth.ambiguous
    for i, row in enumerate(ledger.attempts, 1):
        assert row.requested_model == "model-alias" and row.actual_model == "snapshot-A"
        assert row.provider_request == f"provider-{i}" and row.completion_id == f"reply-{i}"
        assert row.latency_us >= 0 and row.max_output_tokens == 100
    assert "private" not in ledger.model_dump_json()
    public = result.planner_trace
    assert public.token_usage.requests == 3 and public.token_usage.input_tokens == 200
    assert public.token_usage.output_tokens == 20 and public.token_usage.input_reports == 2
    assert (
        "provider-3" not in public.model_dump_json()
        and "snapshot-A" not in public.model_dump_json()
    )


def test_all_details_and_independent_direct_job(send):
    counts = {
        "prompt_tokens": 27,
        "completion_tokens": 15,
        "prompt_tokens_details": {"cached_tokens": 5, "cache_write_tokens": 2, "audio_tokens": 4},
        "completion_tokens_details": {
            "audio_tokens": 4,
            "reasoning_tokens": 5,
            "accepted_prediction_tokens": 3,
            "rejected_prediction_tokens": 1,
        },
    }
    send.return_value = reply(usage=counts)
    with capture_attempts("synthetic") as journal:
        run_planner(PROMPT, {})
        run_planner("move 2F by (10, 5)", {})
    (row,) = journal.ledger().attempts
    assert row.tokens == dict(
        input=27,
        cached=5,
        cache_write=2,
        input_audio=4,
        output=15,
        output_audio=4,
        reasoning=5,
        accepted_prediction=3,
        rejected_prediction=1,
    )
    assert not row.ambiguous
    run_planner(PROMPT, {})
    assert len(journal.ledger().attempts) == 1


@pytest.mark.parametrize(
    "usage",
    [
        {"prompt_tokens": False},
        {"completion_tokens": -1},
        {"completion_tokens": 1.5},
        {"completion_tokens": "private"},
        {"prompt_tokens_details": {"private": 3}},
        {"prompt_tokens_details": True},
        {"total_tokens": 2**64},
        {"other": 0},
        ["private"],
    ],
)
def test_unknown_counters_do_not_break_valid_plan_or_leak_data(send, usage):
    send.return_value = reply(usage=usage)
    with capture_attempts("synthetic") as journal:
        run_planner(PROMPT, {})
    (row,) = journal.ledger().attempts
    assert row.ambiguous and not row.tokens and "private" not in row.model_dump_json()


@pytest.mark.parametrize(
    "failure,expected",
    [
        (httpx.ReadTimeout("private"), "timeout"),
        (httpx.ConnectError("private"), "transport_error"),
        (httpx.Response(200, content=b"private"), "malformed_reply"),
        (reply(ops=[{"op_type": "private"}]), "invalid_proposal"),
        (
            httpx.Response(
                200,
                json={"choices": [{"finish_reason": "stop", "message": {"refusal": "private"}}]},
            ),
            "refusal",
        ),
        (
            httpx.Response(200, json={"choices": [{"finish_reason": "length", "message": {}}]}),
            "incomplete",
        ),
    ],
)
def test_unsuccessful_edit_preserves_attempts(send, failure, expected):
    send.side_effect = [failure, failure]
    with (
        capture_attempts("synthetic") as journal,
        pytest.raises(PlannerTimeoutError if expected == "timeout" else PlannerRetryExhaustedError),
    ):
        run_planner(PROMPT, {})
    ledger = journal.ledger()
    assert [a.outcome for a in ledger.attempts] == [expected] * (1 if expected == "timeout" else 2)
    assert "private" not in ledger.model_dump_json()


def test_record_breach_without_weakening_live_guard(send, monkeypatch):
    monkeypatch.setattr(settings, "llm_cost_policy", CostPolicy(200, 100, 1, 1))
    send.return_value = reply(usage={"prompt_tokens": 101, "completion_tokens": 1})
    with capture_attempts("synthetic") as journal, pytest.raises(PlannerUsageError):
        run_planner(PROMPT, {})
    (row,) = journal.ledger().attempts
    assert row.outcome == "usage_exceeded" and row.tokens["input"] == 101
    send.assert_called_once()


def test_inflight_snapshot_cannot_lose_an_outstanding_call(send):
    started, release = Event(), Event()

    def holding(*args, **kwargs):
        started.set()
        assert release.wait(8)
        return reply()

    send.side_effect = holding
    with capture_attempts("synthetic") as journal, ThreadPoolExecutor(1) as pool:
        job = pool.submit(copy_context().run, run_planner, PROMPT, {})
        try:
            assert started.wait(5)
            (pending,) = journal.ledger().attempts
        finally:
            release.set()
        job.result(timeout=5)
        (complete,) = journal.ledger().attempts
    assert pending.outcome == "in_flight" and pending.latency_us is None
    assert complete.request == pending.request and complete.outcome == "success"


def test_parallel_jobs_share_only_the_selected_private_journal(send):
    send.return_value = reply()
    with capture_attempts("synthetic") as journal, ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(copy_context().run, run_planner, PROMPT, {}) for _ in range(4)]
        for job in jobs:
            job.result(timeout=8)
    rows = journal.ledger().attempts
    assert len({row.job for row in rows}) == len(rows) == 4
    assert all(row.parent is None and row.kind == "initial" for row in rows)
