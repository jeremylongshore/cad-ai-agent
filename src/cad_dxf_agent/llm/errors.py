"""Planner error types for timeout and retry exhaustion."""

from __future__ import annotations


class PlannerCancelledError(Exception):
    """The reviewer withdrew this request before it produced an edit plan."""


class PlannerTimeoutError(Exception):
    """Raised when the planner exceeds its wall-clock timeout."""

    def __init__(self, timeout_seconds: int, message: str | None = None) -> None:
        self.timeout_seconds = timeout_seconds
        super().__init__(message or f"Planner timed out after {timeout_seconds}s")


class PlannerOutputBudgetError(Exception):
    """The configured chat output allowance for this edit has been spent."""

    def __init__(self) -> None:
        super().__init__(
            "The edit reached its model output-token budget. Try a smaller edit or "
            "ask the server operator to increase CAD_LLM_JOB_OUTPUT_TOKENS."
        )


class PlannerWorkerStoppedError(Exception):
    """A provider stopped its own worker before producing an edit plan."""


class PlannerRetryExhaustedError(Exception):
    """Raised when all planner retry attempts have failed."""

    def __init__(self, attempts: int, last_error: Exception | None = None) -> None:
        self.attempts = attempts
        self.last_error = last_error
        msg = f"Planner failed after {attempts} attempt(s)"
        if last_error:
            msg += f": {last_error}"
        super().__init__(msg)


class PlannerCostBudgetError(Exception):
    """Insufficient allowance for the endpoint's input ceiling and one output token."""

    def __init__(self) -> None:
        super().__init__(
            "The edit reached its model cost limit. Use an explicit handle edit or "
            "ask the operator to review CAD_LLM_JOB_MAX_USD."
        )


class PlannerUsageError(Exception):
    """Usage exceeded the endpoint contract. Further requests would be unsafe."""

    def __init__(self) -> None:
        super().__init__(
            "The model exceeded its configured token ceiling. Check endpoint limits and billing."
        )
