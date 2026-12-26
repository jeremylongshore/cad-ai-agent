"""Shared offline evaluation of routing and terminal responses, without model calls."""

from __future__ import annotations

import time

from cad_dxf_agent.llm.intent_router import IntentRouter
from cad_dxf_agent.llm.response_builder import ResponseBuilder
from cad_dxf_agent.models.response_schema import ResponseType, TaskFamily
from cad_dxf_agent.models.scorecard_schema import ScorecardEntry, ScorecardResult, ScoreVerdict

_TERMINAL = {
    TaskFamily.UNSUPPORTED.value: ResponseType.UNSUPPORTED_OPERATION,
    TaskFamily.NEEDS_CLARIFICATION.value: ResponseType.NEEDS_CLARIFICATION,
}


def evaluate_route(entry: ScorecardEntry, router: IntentRouter) -> ScorecardResult:
    """Require exact labels. Independently check the actions of a terminal response."""
    start = time.monotonic()
    intent = router.classify(entry.prompt)
    actual = intent.family.value
    exact = actual == entry.task_family
    ideal = next(
        (t.removeprefix("should_be_") for t in entry.tags if t.startswith("should_be_")), None
    )
    result = ScorecardResult(
        entry_id=entry.entry_id,
        expected_family=entry.task_family,
        actual_task_family=actual,
        ideal_family=ideal,
        score_intent=float(exact),
        verdict=ScoreVerdict.PASS if exact else ScoreVerdict.FAIL,
    )
    failures = [] if exact else [f"Expected family '{entry.task_family}', got '{actual}'"]
    response = ResponseBuilder.routing_response(intent)
    if response is not None:
        result.actual_response_type = response.response_type.value
        result.actual_op_count = len(response.operations)
        result.actual_evidence_count = len(response.evidence)
    if entry.task_family in _TERMINAL:
        result.refusal_passed = (
            response is not None
            and response.response_type == _TERMINAL[entry.task_family]
            and bool(response.message.strip())
            and not response.operations
        )
        if not result.refusal_passed:
            failures.append("Expected an explicit refusal or clarification with zero operations")
    if failures:
        result.verdict = ScoreVerdict.FAIL
        result.failure_reason = "; ".join(failures)
    result.latency_ms = int((time.monotonic() - start) * 1000)
    return result
