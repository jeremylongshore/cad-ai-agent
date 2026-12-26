"""Exercise the configured endpoint and replay a real synthetic edit without a model server."""

import json
from pathlib import Path
from unittest.mock import Mock

import ezdxf
import httpx
import pytest

from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.core.edit_engine import EditEngine
from cad_dxf_agent.core.semantic_model import build_planner_context
from cad_dxf_agent.core.validators import validate_changeset
from cad_dxf_agent.llm.errors import PlannerTimeoutError
from cad_dxf_agent.llm.planner import get_provider, run_planner
from cad_dxf_agent.models.config_schema import RuleConfig
from cad_dxf_agent.models.ops_schema import OpType
from cad_dxf_agent.settings import settings


@pytest.fixture
def post(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "chat-completions")
    monkeypatch.setattr(settings, "llm_base_url", "http://127.0.0.1:11434/v1/")
    monkeypatch.setattr(settings, "llm_model", "qwen2.5:3b")
    monkeypatch.setattr(settings, "llm_api_key", None)
    mock = Mock()
    monkeypatch.setattr(httpx, "post", mock)
    return mock


def test_replay_renames_only_the_requested_room(tmp_path, post):
    # Ollama 0.12.3, qwen2.5:3b (357c53fb659c), single CPU thread.
    # Retained choice from the live run on this synthetic drawing and request.
    capture = Path(__file__).parents[1] / "fixtures" / "chat_room_rename.json"
    post.return_value = httpx.Response(200, content=capture.read_bytes())
    source = tmp_path / "two-labels.dxf"
    doc = ezdxf.new()
    target = doc.modelspace().add_text("STORE").dxf.handle
    doc.modelspace().add_text("OFFICE")
    doc.saveas(source)
    original = source.read_bytes()
    context = load_dxf(source)
    prompt = "Rename the room label STORE to ARCHIVE. Leave OFFICE as drawn."
    rules = RuleConfig()
    proposal = run_planner(
        prompt, build_planner_context(context), context=context, rule_config=rules
    )
    post.assert_called_once()
    sent = post.call_args.kwargs["json"]["messages"][-1]["content"]
    assert f'"drawing_unit":"{context.drawing_unit.name.lower()}"' in sent
    assert proposal.prompt == prompt
    assert proposal.planner_trace.provider_name == "chat-completions"
    assert not validate_changeset(proposal, context, rules).blockers
    (op,) = proposal.operations
    assert (op.op_type, op.target_handle, op.params) == (
        OpType.EDIT_TEXT,
        target,
        {"new_text": "ARCHIVE"},
    )
    engine = EditEngine(source)
    (applied,) = engine.apply_changeset(proposal)
    assert applied.success
    result = engine.save(tmp_path / "edited.dxf")
    assert [entity.text_content for entity in load_dxf(result).entities] == ["ARCHIVE", "OFFICE"]
    assert original == source.read_bytes()
    assert post.call_args.kwargs["headers"] == {}


def test_request_uses_selected_model_history_and_budgets(post, monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", "test-bearer")
    monkeypatch.setattr(settings, "llm_max_output_tokens", 300)
    monkeypatch.setattr(settings, "llm_top_p", 0.8)
    choice = {"finish_reason": "stop", "message": {"content": '{"operations":[],"prompt":"wrong"}'}}
    post.return_value = httpx.Response(200, json={"choices": [choice]})
    proposal = get_provider().plan(
        "Which label?",
        {"file_path": "/private/drawing.dxf", "entities": [{"text": "Büro"}]},
        [{"role": "user", "text": "Show me the labels"}, {"role": "model", "text": "One label."}],
    )
    (url,) = post.call_args.args
    args = post.call_args.kwargs
    body = args["json"]
    assert url == "http://127.0.0.1:11434/v1/chat/completions"
    assert args["headers"] == {"Authorization": "Bearer test-bearer"}
    assert args["trust_env"] is False
    assert args["timeout"] == settings.planner_timeout
    assert body["model"] == "qwen2.5:3b"
    assert body["max_tokens"] == 300 and body["top_p"] == 0.8
    assert body["response_format"]["type"] == "json_schema"
    schema = body["response_format"]["json_schema"]["schema"]
    variants = {
        v["properties"]["op_type"]["const"]: v
        for v in schema["properties"]["operations"]["items"]["anyOf"]
    }
    assert set(variants) == set(OpType)
    assert variants["edit_text"]["properties"]["params"]["required"] == ["new_text", "current_text"]
    assert "target_handle" in variants["edit_text"]["required"]
    assert "insert_point" in variants["add_block"]["properties"]["params"]["required"]
    assert body["stream"] is False and proposal.prompt == "Which label?"
    assert "test-bearer" not in json.dumps(body)
    messages = body["messages"]
    assert messages[1:-1] == [
        {"role": "user", "content": "Show me the labels"},
        {"role": "assistant", "content": "One label."},
    ]
    assert "Büro" in messages[-1]["content"] and "/private/" not in messages[-1]["content"]


@pytest.mark.parametrize(
    ("finish", "message", "error"),
    [
        ("length", {"content": '{"operations":[]}'}, "complete proposal"),
        ("stop", {"content": "{}", "refusal": "declined"}, "complete proposal"),
        ("stop", {"content": "bad"}, "invalid drawing operations"),
        ("stop", {"content": '{"operations":{}}'}, "invalid drawing operations"),
    ],
)
def test_unusable_proposal_is_reported(post, finish, message, error):
    post.return_value = httpx.Response(
        200, json={"choices": [{"finish_reason": finish, "message": message}]}
    )
    with pytest.raises(ValueError, match=error):
        get_provider().plan("Rename", {})


@pytest.mark.parametrize(
    "response",
    [httpx.Response(401, text="private detail"), httpx.Response(200, json={"choices": []})],
)
def test_server_errors_do_not_expose_response_body(post, response):
    post.return_value = response
    with pytest.raises(ValueError, match="HTTP 401|malformed completion") as failure:
        get_provider().plan("Rename", {})
    assert "private detail" not in str(failure.value)


def test_timeout_uses_planner_error(post):
    post.side_effect = httpx.ReadTimeout("read timed out")
    with pytest.raises(PlannerTimeoutError):
        get_provider().plan("Rename", {})


@pytest.mark.parametrize(
    "base", [None, "ftp://example.com", "https://example.com/v1?token=secret-value"]
)
def test_requires_explicit_api_base(post, monkeypatch, base):
    monkeypatch.setattr(settings, "llm_base_url", base)
    with pytest.raises(ValueError, match="CAD_LLM_BASE_URL") as failure:
        get_provider().plan("Rename", {})
    assert "secret-value" not in str(failure.value)
    post.assert_not_called()


def test_connection_failure_explains_configuration(post):
    post.side_effect = httpx.ConnectError("private transport detail")
    with pytest.raises(ValueError, match="CAD_LLM_BASE_URL") as failure:
        get_provider().plan("Rename", {})
    assert "private transport detail" not in str(failure.value)


@pytest.mark.parametrize("current_text", ["STORE", None])
def test_mismatched_or_missing_source_text_rejects_the_entire_proposal(post, current_text):
    params = {"new_text": "ARCHIVE"}
    if current_text is not None:
        params["current_text"] = current_text
    operation = {"op_type": "edit_text", "target_handle": "30", "params": params}
    content = json.dumps({"operations": [operation]})
    post.return_value = httpx.Response(
        200, json={"choices": [{"finish_reason": "stop", "message": {"content": content}}]}
    )
    drawing = {
        "entities": [
            {"type": "TEXT", "handle": "2F", "text": "STORE"},
            {"type": "TEXT", "handle": "30", "text": "OFFICE"},
        ]
    }
    with pytest.raises(ValueError, match="label text and drawing handle"):
        get_provider().plan("Rename STORE to ARCHIVE", drawing)


def _completion(operations, usage=None):
    choice = {
        "finish_reason": "stop",
        "message": {"content": json.dumps({"operations": operations})},
    }
    return httpx.Response(200, json={"choices": [choice], "usage": usage})


@pytest.mark.parametrize(
    ("usage", "second_limit"),
    [
        (None, 15),
        ({"completion_tokens": -5}, 15),
        ({"completion_tokens": True}, 15),
        ({"completion_tokens": 25}, 40),
    ],
)
def test_job_budget_counts_failed_proposals_and_resets_for_next_edit(
    post, monkeypatch, usage, second_limit
):
    monkeypatch.setattr(settings, "llm_max_output_tokens", 50)
    monkeypatch.setattr(settings, "llm_job_output_tokens", 65)
    monkeypatch.setattr(settings, "planner_retry_delay", 0)
    post.side_effect = [
        _completion([{"op_type": "unknown"}], usage),
        _completion([]),
        _completion([]),
    ]
    provider = get_provider()
    for _ in range(2):
        run_planner("Redesign the office entrance", {}, provider=provider)
    assert [call.kwargs["json"]["max_tokens"] for call in post.call_args_list] == [
        50,
        second_limit,
        50,
    ]


def test_correction_uses_remaining_completion_tokens(
    post, monkeypatch, sample_context, rule_config
):
    monkeypatch.setattr(settings, "llm_job_output_tokens", 70)
    monkeypatch.setattr(settings, "llm_max_output_tokens", 50)
    post.side_effect = [
        _completion(
            [{"op_type": "delete_entity", "target_handle": "NOT_IN_DRAWING"}],
            {"prompt_tokens": 81, "completion_tokens": 37},
        ),
        _completion([]),
    ]
    result = run_planner(
        "Redesign the office entrance", {}, context=sample_context, rule_config=rule_config
    )
    assert result.operations == []
    assert result.planner_trace.token_usage.model_dump() == {
        "cost_limit_usd": None,
        "cost_upper_bound_usd": None,
        "requests": 2,
        "input_tokens": 81,
        "input_reports": 1,
        "output_tokens": 37,
        "output_reports": 1,
    }
    assert [call.kwargs["json"]["max_tokens"] for call in post.call_args_list] == [50, 33]
    assert (
        "previous changeset was rejected"
        in post.call_args.kwargs["json"]["messages"][-1]["content"]
    )


def test_failed_transport_spends_allowance_without_another_request(post, monkeypatch):
    from cad_dxf_agent.llm.errors import PlannerOutputBudgetError

    monkeypatch.setattr(settings, "llm_job_output_tokens", 32)
    post.side_effect = httpx.ConnectError("connection lost")
    with pytest.raises(PlannerOutputBudgetError):
        run_planner("Redesign the office entrance", {})
    post.assert_called_once()
    assert post.call_args.kwargs["json"]["max_tokens"] == 32


def test_concurrent_jobs_on_same_provider_have_separate_budgets(post, monkeypatch):
    from collections import defaultdict
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    monkeypatch.setattr(settings, "llm_max_output_tokens", 45)
    monkeypatch.setattr(settings, "llm_job_output_tokens", 60)
    monkeypatch.setattr(settings, "planner_retry_delay", 0)
    provider = get_provider()
    both_started = Barrier(2)
    limits = defaultdict(list)

    def send(url, *, json, **kwargs):
        prompt = json["messages"][-1]["content"]
        key = "lobby" if "lobby" in prompt else "storeroom"
        limits[key].append(json["max_tokens"])
        if len(limits[key]) == 1:
            both_started.wait(timeout=5)
            return _completion([{"op_type": "unknown"}])
        return _completion([])

    post.side_effect = send
    with ThreadPoolExecutor(max_workers=2) as executor:
        jobs = [
            executor.submit(run_planner, f"Redesign the {room}", {}, provider)
            for room in ("lobby", "storeroom")
        ]
        for job in jobs:
            result = job.result(timeout=10)
            assert result.operations == []
            assert result.planner_trace.token_usage.requests == 2
    assert limits == {"lobby": [45, 15], "storeroom": [45, 15]}


def test_truncated_last_completion_reports_budget_and_full_valid_reply_can_succeed(
    post, monkeypatch
):
    from cad_dxf_agent.llm.errors import PlannerOutputBudgetError

    monkeypatch.setattr(settings, "llm_job_output_tokens", 25)
    choice = {"finish_reason": "length", "message": {"content": "{"}}
    post.side_effect = [
        httpx.Response(200, json={"choices": [choice], "usage": {"completion_tokens": 25}}),
        _completion([], {"completion_tokens": 25}),
    ]
    with pytest.raises(PlannerOutputBudgetError):
        run_planner("Redesign the office entrance", {})
    assert run_planner("Review the office again", {}).operations == []
    assert [call.kwargs["json"]["max_tokens"] for call in post.call_args_list] == [25, 25]


def test_usage_recovers_after_unusable_reply_and_resets_between_edits(post, monkeypatch):
    monkeypatch.setattr(settings, "planner_retry_delay", 0)
    post.side_effect = [
        httpx.Response(
            200, json={"choices": [], "usage": {"prompt_tokens": 39, "completion_tokens": True}}
        ),
        _completion([], {"prompt_tokens": 7, "completion_tokens": 0}),
        _completion([], {"prompt_tokens": -2, "completion_tokens": "8"}),
    ]
    first = run_planner("Review this office", {}, get_provider())
    second = run_planner("Review this office", {}, get_provider())
    assert first.planner_trace.token_usage.model_dump() == {
        "cost_limit_usd": None,
        "cost_upper_bound_usd": None,
        "requests": 2,
        "input_tokens": 46,
        "input_reports": 2,
        "output_tokens": 0,
        "output_reports": 1,
    }
    assert second.planner_trace.token_usage.model_dump() == {
        "cost_limit_usd": None,
        "cost_upper_bound_usd": None,
        "requests": 1,
        "input_tokens": None,
        "input_reports": 0,
        "output_tokens": None,
        "output_reports": 0,
    }


@pytest.mark.parametrize("mistake", ["protected-label", "replacement", "extra", "delete"])
def test_named_rename_withholds_a_conflicting_model_proposal(post, mistake):
    drawing = {
        "entities": [
            {"type": "MTEXT", "handle": "2F", "text": "STORE"},
            {"type": "TEXT", "handle": "30", "text": "OFFICE"},
        ]
    }
    target, source = ("30", "OFFICE") if mistake == "protected-label" else ("2F", "STORE")
    replacement = "STORAGE" if mistake == "replacement" else "ARCHIVE"
    operations = [
        {
            "op_type": "edit_text",
            "target_handle": target,
            "params": {"current_text": source, "new_text": replacement},
        }
    ]
    delete = {"op_type": "delete_entity", "target_handle": "30", "params": {}}
    if mistake == "extra":
        operations.append(delete)
    if mistake == "delete":
        operations = [delete]
    post.return_value = _completion(operations, {"prompt_tokens": 596, "completion_tokens": 31})
    result = run_planner("Rename the room label STORE to ARCHIVE. Leave OFFICE as drawn.", drawing)
    assert not result.operations
    assert "Select the intended label" in result.message
    assert result.planner_trace.token_usage.output_tokens == 31


def test_duplicate_label_needs_selection_even_when_one_is_in_another_layout(post):
    drawing = {
        "entities": [
            {"type": "TEXT", "handle": "2F", "text": "Store 1", "space": "Model"},
            {"type": "MTEXT", "handle": "30", "text": "Store 1", "space": "Floor 2"},
        ]
    }
    prompt = 'Rename "Store 1" to "Archive 1".'
    result = run_planner(prompt, drawing)
    assert not result.operations and "Select" in result.message
    post.assert_not_called()
    drawing["selected_handles"] = ["30"]
    result = run_planner(prompt, drawing)
    post.assert_not_called()
    assert result.planner_trace.deterministic
    (op,) = result.operations
    assert (op.target_handle, op.target_space, op.params) == (
        "30",
        "Floor 2",
        {"new_text": "Archive 1"},
    )


@pytest.mark.parametrize(
    ("prompt", "drawing"),
    [
        ("Rename STORE to ARCHIVE", {"entities": []}),
        ("Rename STORE to ARCHIVE. Leave STORE unchanged.", {}),
        (
            "Rename STORE to ARCHIVE",
            {
                "entities_truncated": True,
                "entities": [{"type": "TEXT", "handle": "2F", "text": "STORE"}],
            },
        ),
    ],
)
def test_unresolved_named_rename_asks_before_calling_provider(post, prompt, drawing):
    result = run_planner(prompt, drawing)
    assert not result.operations and result.message
    post.assert_not_called()


@pytest.mark.parametrize(
    "prompt",
    [
        "Rename STORE to ARCHIVE and move OFFICE to the right",
        "Rename it to ARCHIVE",
        "Rename the text label to UPDATED",
    ],
)
def test_other_rename_requests_use_the_regular_planner(post, prompt):
    post.return_value = _completion([])
    run_planner(prompt, {})
    post.assert_called_once()


@pytest.fixture
def priced(monkeypatch, post):
    from cad_dxf_agent.llm.cost import CostPolicy

    # Reserve $0.000100 for 100 input tokens, then $0.000002 per output token.
    monkeypatch.setenv("CAD_LLM_JOB_MAX_USD", "0.000301")
    monkeypatch.setenv("CAD_LLM_ENDPOINT_MAX_INPUT_TOKENS", "100")
    monkeypatch.setenv("CAD_LLM_INPUT_USD_PER_MILLION", "1")
    monkeypatch.setenv("CAD_LLM_OUTPUT_USD_PER_MILLION", "2")
    monkeypatch.setattr(settings, "llm_cost_policy", CostPolicy.from_env())
    monkeypatch.setattr(settings, "planner_retry_delay", 0)
    monkeypatch.setattr(settings, "llm_max_output_tokens", 50)
    return post


@pytest.mark.parametrize(
    ("counts", "next_request", "upper"),
    [
        ({"prompt_tokens": 81, "completion_tokens": 37}, 23, "0.000155"),
        ({"prompt_tokens": 81}, 10, "0.000181"),
        ({"prompt_tokens": True, "completion_tokens": 37}, 13, "0.000174"),
        ({"prompt_tokens": 0, "completion_tokens": 0}, 50, "0"),
    ],
)
def test_cost_released_only_for_known_usage(priced, counts, next_request, upper):
    priced.side_effect = [
        _completion([{"op_type": "unknown"}], counts),
        _completion([], {"prompt_tokens": 0, "completion_tokens": 0}),
        _completion([]),
    ]
    provider = get_provider()
    first = run_planner("Redesign the office entrance", {}, provider=provider)
    second = run_planner("Redesign the office entrance", {}, provider=provider)
    assert [call.kwargs["json"]["max_tokens"] for call in priced.call_args_list] == [
        50,
        next_request,
        50,
    ]
    assert first.planner_trace.token_usage.cost_upper_bound_usd == upper
    assert first.planner_trace.token_usage.cost_limit_usd == "0.000301"
    assert second.planner_trace.token_usage.cost_upper_bound_usd == "0.0002"


@pytest.mark.parametrize("failure", ["transport", "bad-reply", "no-counters"])
def test_unreported_cost_prevents_unaffordable_retry(priced, failure):
    from cad_dxf_agent.llm.errors import PlannerCostBudgetError

    priced.side_effect = [
        {
            "transport": httpx.ConnectError("private provider"),
            "bad-reply": httpx.Response(200, text="not json"),
            "no-counters": _completion([{"op_type": "unknown"}]),
        }[failure]
    ]
    with pytest.raises(PlannerCostBudgetError):
        run_planner("Redesign the office entrance", {})
    assert priced.call_count == 1


@pytest.mark.parametrize("counts", [{"prompt_tokens": 101}, {"completion_tokens": 51}])
def test_contract_breach_is_terminal(priced, counts):
    from cad_dxf_agent.llm.errors import PlannerUsageError

    priced.return_value = _completion([], counts)
    with pytest.raises(PlannerUsageError):
        run_planner("Redesign the office entrance", {})
    assert priced.call_count == 1


def test_cost_correction_obeys_both_limits(priced, sample_context, rule_config, monkeypatch):
    monkeypatch.setattr(settings, "llm_job_output_tokens", 70)
    priced.side_effect = [
        _completion(
            [{"op_type": "delete_entity", "target_handle": "NOT_IN_DRAWING"}],
            {"prompt_tokens": 81, "completion_tokens": 37},
        ),
        _completion([]),
    ]
    result = run_planner(
        "Redesign the office entrance", {}, context=sample_context, rule_config=rule_config
    )
    assert priced.call_args.kwargs["json"]["max_tokens"] == 23
    assert result.planner_trace.token_usage.cost_upper_bound_usd == "0.000301"


def test_cost_concurrent_jobs_have_separate_reservations(priced):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    barrier = Barrier(2)

    def reply(*args, **kwargs):
        barrier.wait(timeout=4)
        return _completion([])

    priced.side_effect = reply
    provider = get_provider()
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [
            pool.submit(run_planner, "Redesign the office entrance", {}, provider) for _ in range(2)
        ]
        for job in jobs:
            assert job.result().planner_trace.token_usage.cost_upper_bound_usd == "0.0002"
    assert priced.call_count == 2


def test_exact_cost_in_subcent_units(priced, monkeypatch):
    from cad_dxf_agent.llm.cost import CostPolicy

    monkeypatch.setenv("CAD_LLM_JOB_MAX_USD", "0.000001")
    monkeypatch.setenv("CAD_LLM_INPUT_USD_PER_MILLION", "0.000001")
    monkeypatch.setenv("CAD_LLM_OUTPUT_USD_PER_MILLION", "0.333301")
    monkeypatch.setattr(settings, "llm_cost_policy", CostPolicy.from_env())
    priced.return_value = _completion([])
    result = run_planner("Redesign the office entrance", {})
    assert priced.call_args.kwargs["json"]["max_tokens"] == 2
    assert result.planner_trace.token_usage.cost_upper_bound_usd == "0.000000666702"


@pytest.mark.parametrize("invalid", ["", "-1", "nan", "1e-6", "0.0000001", "1,000", "Inf"])
def test_invalid_budget_cannot_disable_enforcement(priced, monkeypatch, invalid):
    from cad_dxf_agent.llm.cost import CostPolicy

    monkeypatch.setenv("CAD_LLM_JOB_MAX_USD", invalid)
    with pytest.raises(ValueError, match="CAD_LLM_JOB_MAX_USD"):
        CostPolicy.from_env()


def test_missing_ceiling_or_zero_rate_rejected(priced, monkeypatch):
    from cad_dxf_agent.llm.cost import CostPolicy

    monkeypatch.setenv("CAD_LLM_OUTPUT_USD_PER_MILLION", "0")
    with pytest.raises(ValueError, match="positive"):
        CostPolicy.from_env()
    monkeypatch.delenv("CAD_LLM_ENDPOINT_MAX_INPUT_TOKENS")
    with pytest.raises(ValueError, match="CAD_LLM_ENDPOINT_MAX_INPUT_TOKENS"):
        CostPolicy.from_env()


def test_zero_cost_keeps_explicit_moves_offline(post, sample_dxf, monkeypatch):
    from cad_dxf_agent.llm.cost import CostPolicy

    monkeypatch.setenv("CAD_LLM_JOB_MAX_USD", "0")
    monkeypatch.setattr(settings, "llm_cost_policy", CostPolicy.from_env())
    drawing = build_planner_context(load_dxf(sample_dxf))
    handle = drawing["entities"][0]["handle"]
    plan = run_planner(f"move {handle} by (10, 5)", drawing)
    assert plan.planner_trace.deterministic
    assert plan.operations[0].target_handle == handle
    post.assert_not_called()


def test_truncated_last_request_reports_the_cost_limit(priced, monkeypatch):
    from cad_dxf_agent.llm.errors import PlannerCostBudgetError

    monkeypatch.setattr(settings, "planner_max_retries", 1)
    choice = {"finish_reason": "length", "message": {"content": "{"}}
    priced.return_value = httpx.Response(200, json={"choices": [choice]})
    with pytest.raises(PlannerCostBudgetError):
        run_planner("Redesign the office entrance", {})
    assert priced.call_count == 1
