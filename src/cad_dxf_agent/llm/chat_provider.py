"""Text-only planner for an operator-configured Chat Completions endpoint."""

from __future__ import annotations

import json
import logging
import time
from contextvars import ContextVar

import httpx
from pydantic import BaseModel

from ..models.ops_schema import ChangeSet, OpType
from ..models.trace_schema import PlannerTokenUsage, PlannerTrace
from ..settings import settings
from .attempts import measure_request
from .cost import EditBudget, dollars, job_cost
from .errors import PlannerOutputBudgetError, PlannerTimeoutError
from .prompt_templates import SYSTEM_PROMPT, format_planner_prompt
from .providers import PlannerProvider
from .response_parser import parse_planner_response
from .tool_definitions import ADD_LINE, EDIT_TOOLS

# The planner worker owns a separate context for each edit, even with a shared provider.
remaining_job_tokens: ContextVar[int | None] = ContextVar("remaining_job_tokens", default=None)
job_token_usage: ContextVar[PlannerTokenUsage | None] = ContextVar("job_token_usage", default=None)
logger = logging.getLogger(__name__)


class _Message(BaseModel):
    content: str | None = None
    refusal: str | None = None


class _Choice(BaseModel):
    finish_reason: str
    message: _Message


class _Reply(BaseModel):
    choices: list[_Choice]
    usage: object = None


def _proposal_schema() -> dict:
    """Describe EditOperation using the engine's existing edit tool parameter schemas."""
    variants = []
    supported = set(OpType)
    for tool in EDIT_TOOLS:
        name = tool["name"]
        if name not in supported:
            continue
        arguments = tool["parameters"]
        params = dict(arguments["properties"])
        required = list(arguments["required"])
        properties: dict = {"op_type": {"const": name}}
        fields = ["op_type", "params"]
        if "handle" in params:
            properties["target_handle"] = params.pop("handle")
            required.remove("handle")
            fields.append("target_handle")
        if name == OpType.EDIT_TEXT:
            params["current_text"] = {
                "type": "string",
                "description": "Exact source label before editing.",
            }
            required.append("current_text")
        if name == OpType.ADD_BLOCK:
            # The tool takes flat x and y; the edit engine takes an insertion point.
            for key in ("x", "y"):
                del params[key]
                required.remove(key)
            params["insert_point"] = ADD_LINE["parameters"]["properties"]["start"]
            required.append("insert_point")
        properties.update(
            params={
                "type": "object",
                "properties": params,
                "required": required,
                "additionalProperties": False,
            },
            target_layer={"type": "string"},
            target_space={"type": "string"},
        )
        variants.append(
            {
                "type": "object",
                "properties": properties,
                "required": fields,
                "additionalProperties": False,
            }
        )
    return {
        "type": "object",
        "properties": {
            "operations": {"type": "array", "items": {"anyOf": variants}},
            "message": {"type": "string"},
            "revision_label": {"type": "string"},
        },
        "required": ["operations"],
        "additionalProperties": False,
    }


class ChatCompletionsProvider(PlannerProvider):
    name = "chat-completions"
    requires_api_key = False

    def plan(
        self,
        prompt: str,
        drawing_context: dict,
        conversation_history: list[dict] | None = None,
    ) -> ChangeSet:
        if not settings.llm_base_url or not settings.llm_model:
            raise ValueError("Set CAD_LLM_BASE_URL and CAD_LLM_MODEL for chat-completions.")
        try:
            url = httpx.URL(settings.llm_base_url)
        except httpx.InvalidURL:
            raise ValueError("CAD_LLM_BASE_URL must be a valid HTTP(S) API base.") from None
        if (
            url.scheme not in {"http", "https"}
            or not url.host
            or url.userinfo
            or url.query
            or url.fragment
        ):
            raise ValueError(
                "CAD_LLM_BASE_URL needs an HTTP(S) base without credentials, query or fragment."
            )
        endpoint = str(url).rstrip("/") + "/chat/completions"

        messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        roles = {"user": "user", "model": "assistant", "assistant": "assistant"}
        for turn in conversation_history or []:
            role = roles.get(turn.get("role", ""))
            content = turn.get("text", turn.get("content"))
            if role and isinstance(content, str):
                messages.append({"role": role, "content": content})

        drawing = {key: value for key, value in drawing_context.items() if key != "file_path"}
        messages.append(
            {
                "role": "user",
                "content": format_planner_prompt(
                    prompt, json.dumps(drawing, ensure_ascii=False, separators=(",", ":"))
                ),
            }
        )
        remaining = remaining_job_tokens.get()
        # Direct calls to plan() represent one completion outside a managed planner job.
        limit = settings.llm_job_output_tokens if remaining is None else remaining
        max_tokens = settings.llm_max_output_tokens
        if max_tokens <= 0:
            raise ValueError("CAD_LLM_MAX_OUTPUT_TOKENS must be positive.")
        if limit is not None:
            if limit == 0:
                raise PlannerOutputBudgetError()
            max_tokens = min(max_tokens, limit)
        budget = job_cost.get()
        if budget is None and settings.llm_cost_policy:
            budget = EditBudget(settings.llm_cost_policy)
        if budget:
            max_tokens = budget.reserve(max_tokens)
        payload = {
            "model": settings.llm_model,
            "messages": messages,
            "stream": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "drawing_edit_proposal", "schema": _proposal_schema()},
            },
            "temperature": settings.llm_temperature,
            "max_tokens": max_tokens,
        }
        if settings.llm_top_p is not None:
            payload["top_p"] = settings.llm_top_p
        headers = (
            {"Authorization": f"Bearer {settings.llm_api_key}"} if settings.llm_api_key else {}
        )
        start = time.monotonic()
        if remaining is not None:
            # A failed transport or unreadable reply may already have consumed the reservation.
            remaining_job_tokens.set(remaining - max_tokens)
        usage = job_token_usage.get() or PlannerTokenUsage()
        usage.requests += 1
        with measure_request(settings.llm_model, max_tokens) as call:
            try:
                response = httpx.post(
                    endpoint,
                    json=payload,
                    headers=headers,
                    timeout=settings.planner_timeout,
                    trust_env=False,
                )
                if call:
                    call.received(response)
                if response.status_code != 200:
                    raise ValueError(
                        f"Chat endpoint returned HTTP {response.status_code}. "
                        "Check the server, model and credentials."
                    )
                try:
                    body = response.json()
                    if isinstance(body, dict):
                        if budget:
                            budget.settle(body.get("usage"), max_tokens)
                        usage.record(body.get("usage"))
                    reply = _Reply.model_validate(body)
                    choice = reply.choices[0]
                except (ValueError, IndexError):
                    raise ValueError("Chat endpoint returned a malformed completion.") from None
            except httpx.TimeoutException:
                raise PlannerTimeoutError(settings.planner_timeout) from None
            except httpx.RequestError:
                raise ValueError(
                    "Chat endpoint unreachable. Check CAD_LLM_BASE_URL and the model server."
                ) from None
            finally:
                if budget:
                    usage.cost_limit_usd = dollars(budget.policy.limit)
                    usage.cost_upper_bound_usd = dollars(budget.charged)
                logger.info("Chat planner token usage %s", usage.model_dump_json())
            if remaining is not None and isinstance(reply.usage, dict):
                spent = reply.usage.get("completion_tokens")
                if type(spent) is int and spent >= 0:
                    remaining_job_tokens.set(max(0, remaining - spent))
            if call:
                call.outcome = "refusal" if choice.message.refusal else "incomplete"
            if choice.finish_reason == "length" and remaining_job_tokens.get() == 0:
                raise PlannerOutputBudgetError()
            if choice.finish_reason == "length" and budget:
                budget.affordable_output()
            if (
                choice.finish_reason != "stop"
                or choice.message.refusal
                or not choice.message.content
            ):
                raise ValueError(
                    "Chat endpoint returned no complete proposal. "
                    "Check the request and token limit."
                )
            if call:
                call.outcome = "invalid_proposal"
            try:
                changeset = parse_planner_response(choice.message.content, prompt)
            except (TypeError, ValueError):
                raise ValueError("Chat endpoint returned invalid drawing operations.") from None
            source_labels = {
                entity["handle"]: entity.get("text")
                for entity in drawing.get("entities", [])
                if entity.get("type") in {"TEXT", "MTEXT"} and "handle" in entity
            }
            for op in changeset.operations:
                if op.op_type == OpType.EDIT_TEXT:
                    current_text = op.params.pop("current_text", None)
                    if (
                        not isinstance(current_text, str)
                        or source_labels.get(op.target_handle) != current_text
                    ):
                        raise ValueError(
                            "The proposed label text and drawing handle do not match. "
                            "Select the intended label and retry."
                        )
            changeset.prompt = prompt
            changeset.planner_trace = PlannerTrace(
                provider_name=self.name,
                total_turns=1,
                token_usage=usage.model_copy(),
                total_duration_ms=(time.monotonic() - start) * 1000,
            )
            return changeset
