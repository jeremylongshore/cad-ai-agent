"""Planner trace schema — structured record of agent turn-by-turn behavior.

Captures tool calls, timings, and results for each agent turn so the
UI can display what the LLM did and how long each step took.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ToolCall(BaseModel):
    """A single tool invocation within an agent turn."""

    name: str
    args: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    duration_ms: float = 0.0


class AgentTurn(BaseModel):
    """One full agent turn: LLM response + tool executions."""

    turn_number: int
    tool_calls: list[ToolCall] = Field(default_factory=list)
    duration_ms: float = 0.0


class PlannerTokenUsage(BaseModel):
    """Provider-reported totals and the number of requests contributing to each."""

    requests: int = 0
    input_tokens: int | None = None
    input_reports: int = 0
    output_tokens: int | None = None
    output_reports: int = 0
    cost_upper_bound_usd: str | None = None
    cost_limit_usd: str | None = None

    def record(self, usage: object) -> None:
        if not isinstance(usage, dict):
            return
        incoming = usage.get("prompt_tokens")
        outgoing = usage.get("completion_tokens")
        if type(incoming) is int and incoming >= 0:
            self.input_tokens = (self.input_tokens or 0) + incoming
            self.input_reports += 1
        if type(outgoing) is int and outgoing >= 0:
            self.output_tokens = (self.output_tokens or 0) + outgoing
            self.output_reports += 1


class PlannerTrace(BaseModel):
    """Complete trace of a planner invocation."""

    provider_name: str = ""
    total_turns: int = 0
    total_duration_ms: float = 0.0
    turns: list[AgentTurn] = Field(default_factory=list)
    deterministic: bool = False
    token_usage: PlannerTokenUsage | None = None
