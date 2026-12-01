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
