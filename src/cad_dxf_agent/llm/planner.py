"""Planner — orchestrates prompt-to-changeset flow via provider backends."""

from __future__ import annotations

import logging
import time
from asyncio import CancelledError
from collections.abc import Callable
from contextvars import copy_context
from pathlib import Path
from threading import BoundedSemaphore, Event, Thread

from ..core.validators import validate_changeset
from ..models.cad_schema import DrawingContext
from ..models.config_schema import RuleConfig
from ..models.ops_schema import ChangeSet
from ..models.trace_schema import PlannerTokenUsage, PlannerTrace
from ..otel import get_tracer
from ..settings import settings
from .attempts import begin_job, mark_rejected
from .chat_provider import ChatCompletionsProvider, job_token_usage, remaining_job_tokens
from .cost import EditBudget, job_cost
from .errors import (
    PlannerCancelledError,
    PlannerCostBudgetError,
    PlannerOutputBudgetError,
    PlannerRetryExhaustedError,
    PlannerTimeoutError,
    PlannerUsageError,
    PlannerWorkerStoppedError,
)
from .mock_provider import MockProvider
from .providers import PlannerProvider

logger = logging.getLogger(__name__)
tracer = get_tracer(__name__)

# A synchronous custom provider can keep running after its caller times out.
_provider_slots = BoundedSemaphore(4)


def _is_import_path(spec: str) -> bool:
    """True if ``spec`` looks like a dotted import path to a custom provider.

    Accepts ``package.module:Attr`` (canonical) or ``package.module.Attr``.
    Bare names like ``openai`` or ``totally-unknown-xyz`` are NOT import paths
    and fall through to the mock fallback, preserving existing behaviour.
    """
    return ":" in spec or "." in spec


def _load_custom_provider(spec: str) -> PlannerProvider:
    """Dynamically load a user-supplied :class:`PlannerProvider` (bring-your-own).

    ``spec`` is ``package.module:Attr`` (preferred) or ``package.module.Attr``.
    ``Attr`` may be a ``PlannerProvider`` subclass (instantiated with no
    arguments) or an already-constructed ``PlannerProvider`` instance. A custom
    provider reads its own configuration (keys, endpoints, model) from the
    environment in its constructor.

    Misconfiguration is a hard error — a broken custom provider never silently
    falls back to mock, so failures surface immediately instead of producing
    keyword-matched nonsense.

    Raises:
        ValueError: spec malformed, module/attribute unimportable, the attribute
            is not constructible with no arguments, or the loaded object is not a
            ``PlannerProvider``.
    """
    import importlib

    if ":" in spec:
        module_path, _, attr = spec.partition(":")
    else:
        module_path, _, attr = spec.rpartition(".")
    if not module_path or not attr:
        raise ValueError(
            f"CAD_LLM_PROVIDER='{spec}' is not a valid provider import path. "
            "Use 'your_package.module:YourProvider'."
        )

    try:
        module = importlib.import_module(module_path)
    except ImportError as exc:
        raise ValueError(
            f"CAD_LLM_PROVIDER='{spec}': could not import module '{module_path}' ({exc})."
        ) from exc
    try:
        obj = getattr(module, attr)
    except AttributeError as exc:
        raise ValueError(
            f"CAD_LLM_PROVIDER='{spec}': module '{module_path}' has no attribute '{attr}'."
        ) from exc

    if isinstance(obj, type):
        try:
            provider: object = obj()
        except Exception as exc:
            raise ValueError(
                f"CAD_LLM_PROVIDER='{spec}': could not instantiate {attr}() — a custom "
                "provider must be constructible with no arguments and read its config "
                f"from the environment ({exc})."
            ) from exc
    else:
        provider = obj

    if not isinstance(provider, PlannerProvider):
        raise ValueError(
            f"CAD_LLM_PROVIDER='{spec}': {attr} must be a PlannerProvider subclass or "
            f"instance, got {type(provider).__name__}."
        )
    logger.info("Loaded custom planner provider: %s", provider.name)
    return provider


def get_provider(
    provider_name: str | None = None,
    image_path: Path | None = None,
    request_class: str = "modify",
) -> PlannerProvider:
    """Get the configured planner provider.

    Defaults to mock provider if no provider is configured or if CAD_LLM_PROVIDER=mock.

    Args:
        provider_name: Override for the provider name.
        image_path: Optional path to a rendered PNG for vision-augmented planning.
        request_class: RequestClass value for tool narrowing (default "modify").
    """
    raw = provider_name or settings.llm_provider
    name = raw.lower()

    if name == "mock":
        return MockProvider()

    if name == "chat-completions":
        return ChatCompletionsProvider()

    if name == "mock-agent":
        from .agent_provider import MockAgentProvider

        return MockAgentProvider()

    # Bring-your-own-provider: an unknown name shaped like a dotted import path
    # ("your_pkg.module:YourProvider") is loaded dynamically and validated as a
    # PlannerProvider. Bare unknown names fall back to mock.
    if _is_import_path(raw):
        return _load_custom_provider(raw)
    logger.warning("Unknown provider '%s', falling back to mock", name)
    return MockProvider()


def _remaining_seconds(deadline: float, timeout: int, cancelled: Event | None) -> float:
    if cancelled is not None and cancelled.is_set():
        raise PlannerCancelledError()
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise PlannerTimeoutError(timeout)
    return remaining


def _run_with_timeout(
    run: Callable[[float], ChangeSet], timeout: int, cancelled: Event | None
) -> ChangeSet:
    """Bound admission and the entire provider job, including retries and validation."""
    deadline = time.monotonic() + timeout
    slots = _provider_slots
    # A stopped waiter must not take a slot when an unrelated job finishes.
    while True:
        remaining = _remaining_seconds(deadline, timeout, cancelled)
        if slots.acquire(timeout=min(remaining, 0.1) if cancelled is not None else remaining):
            break

    outcome: ChangeSet | Exception | None = None

    def call_provider() -> None:
        nonlocal outcome
        try:
            _remaining_seconds(deadline, timeout, cancelled)
            changeset = run(deadline)
            _remaining_seconds(deadline, timeout, cancelled)
        except (SystemExit, KeyboardInterrupt, GeneratorExit, CancelledError):
            # A plugin may stop its worker. The caller owns a separate thread or event loop.
            return
        except Exception as exc:
            outcome = exc
        else:
            outcome = changeset
        finally:
            slots.release()

    try:
        worker = Thread(
            target=copy_context().run, args=(call_provider,), name="cad-planner", daemon=True
        )
        worker.start()
    except BaseException:
        slots.release()
        raise

    # A synchronous provider may outlive its caller. Only the worker releases
    # its slot, including when the reviewer has already started another edit.
    while worker.is_alive():
        remaining = _remaining_seconds(deadline, timeout, cancelled)
        worker.join(timeout=min(remaining, 0.1) if cancelled is not None else remaining)
    if cancelled is not None and cancelled.is_set():
        raise PlannerCancelledError()
    if outcome is None:
        raise PlannerWorkerStoppedError("The model provider stopped before returning a plan.")
    if isinstance(outcome, Exception):
        raise outcome
    return outcome


def _format_validation_feedback(
    original_prompt: str,
    blockers: list,
) -> str:
    """Format validation blockers into a corrective prompt for the LLM."""
    blocker_lines = "\n".join(
        f"  - Op {b.operation_index}: {b.message}"
        if b.operation_index is not None
        else f"  - {b.message}"
        for b in blockers
    )
    return (
        f"Your previous changeset was rejected by validation with these errors:\n"
        f"{blocker_lines}\n\n"
        f"Please fix these issues and try again. Original request: {original_prompt}"
    )


def run_planner(
    prompt: str,
    drawing_context: dict,
    provider: PlannerProvider | None = None,
    image_path: Path | None = None,
    context: DrawingContext | None = None,
    rule_config: RuleConfig | None = None,
    conversation_history: list[dict] | None = None,
    request_class: str = "modify",
    cancelled: Event | None = None,
) -> ChangeSet:
    """Run the planner to generate a changeset from a user prompt.

    Tries deterministic planning first for obvious operations.
    Falls back to the LLM provider with timeout and retry logic.

    When *context* and *rule_config* are provided, validates the changeset
    after each LLM call.  If validation finds blockers, the errors are
    formatted into a corrective prompt and the LLM is re-called (up to
    ``settings.planner_max_validation_retries`` times).

    Args:
        prompt: Natural-language edit request from the user.
        drawing_context: Drawing context dict from semantic_model.build_planner_context().
        provider: Optional override for the planner provider.
        image_path: Optional path to a rendered PNG for vision-augmented planning.
        context: Optional DrawingContext for in-loop validation.
        rule_config: Optional RuleConfig for in-loop validation.
        cancelled: Optional signal to stop waiting and prevent further model turns.

    Returns:
        Validated ChangeSet with structured operations.

    Raises:
        PlannerCancelledError: If the caller withdraws the request.
        PlannerTimeoutError: If the planner exceeds wall-clock timeout.
        PlannerWorkerStoppedError: If the provider exits or cancels its worker.
        PlannerRetryExhaustedError: If all retry attempts fail.
    """
    if cancelled is not None and cancelled.is_set():
        raise PlannerCancelledError()
    with tracer.start_as_current_span("cad.run_planner") as span:
        from .deterministic_planner import deterministic_plan, named_label_request

        rename = named_label_request(prompt, drawing_context)
        det_result = None
        if rename is None:
            det_result = deterministic_plan(prompt, drawing_context)
        elif rename.clarification_required or drawing_context.get("selected_handles"):
            det_result = rename
        if det_result is not None:
            span.set_attribute("cad.mode", "deterministic")
            span.set_attribute("cad.ops.count", det_result.op_count)
            logger.info(
                "Deterministic plan used (%d ops)",
                det_result.op_count,
            )
            det_result.planner_trace = PlannerTrace(
                provider_name="deterministic",
                total_turns=0,
                total_duration_ms=0.0,
                deterministic=True,
            )
            return det_result

        timeout = settings.planner_timeout

        def run_attempts(deadline: float) -> ChangeSet:
            begin_job()
            active_provider = provider
            if active_provider is None:
                active_provider = get_provider(image_path=image_path, request_class=request_class)
            policy = settings.llm_cost_policy
            job_cost.set(
                EditBudget(policy)
                if policy and isinstance(active_provider, ChatCompletionsProvider)
                else None
            )
            job_token_usage.set(
                PlannerTokenUsage()
                if isinstance(active_provider, ChatCompletionsProvider)
                else None
            )
            remaining_job_tokens.set(
                settings.llm_job_output_tokens
                if isinstance(active_provider, ChatCompletionsProvider)
                else None
            )
            _remaining_seconds(deadline, timeout, cancelled)
            span.set_attribute("cad.mode", active_provider.name)
            logger.info("Running planner")
            max_retries = settings.planner_max_retries
            retry_delay = settings.planner_retry_delay
            last_error: Exception | None = None

            for attempt in range(1, max_retries + 1):
                try:
                    _remaining_seconds(deadline, timeout, cancelled)
                    changeset = active_provider.plan(prompt, drawing_context, conversation_history)
                    _remaining_seconds(deadline, timeout, cancelled)
                    span.set_attribute("cad.planner.attempt", attempt)
                    logger.info(
                        "Planner returned %d operation(s) on attempt %d",
                        changeset.op_count,
                        attempt,
                    )

                    # Validation feedback loop (only when context + rules provided)
                    if context is not None and rule_config is not None:
                        max_val_retries = settings.planner_max_validation_retries
                        for val_attempt in range(1, max_val_retries + 1):
                            result = validate_changeset(changeset, context, rule_config)
                            if not result.blockers:
                                break
                            mark_rejected()
                            logger.warning(
                                "Validation found %d blocker(s) on attempt %d/%d: %s",
                                len(result.blockers),
                                val_attempt,
                                max_val_retries,
                                "; ".join(b.message for b in result.blockers),
                            )
                            if val_attempt >= max_val_retries:
                                logger.warning(
                                    "Validation retries exhausted, returning last changeset"
                                )
                                break
                            corrective = _format_validation_feedback(prompt, result.blockers)
                            _remaining_seconds(deadline, timeout, cancelled)
                            changeset = active_provider.plan(
                                corrective, drawing_context, conversation_history
                            )
                            _remaining_seconds(deadline, timeout, cancelled)

                    # Always use the original request, even after a corrective model turn.
                    if rename and changeset.operations:
                        expected = rename.operations[0]
                        if len(changeset.operations) == 1 and (
                            changeset.operations[0].op_type == expected.op_type
                            and changeset.operations[0].target_handle == expected.target_handle
                            and changeset.operations[0].params == expected.params
                        ):
                            changeset.operations = [expected]
                        else:
                            mark_rejected()
                            changeset = ChangeSet(
                                prompt=prompt,
                                clarification_required=True,
                                message="The proposal did not match the requested label rename. "
                                "Select the intended label and retry.",
                                planner_trace=changeset.planner_trace,
                            )
                    span.set_attribute("cad.ops.count", changeset.op_count)
                    return changeset
                except (
                    PlannerCancelledError,
                    PlannerTimeoutError,
                    PlannerOutputBudgetError,
                    PlannerCostBudgetError,
                    PlannerUsageError,
                ):
                    raise
                except Exception as exc:
                    _remaining_seconds(deadline, timeout, cancelled)
                    last_error = exc
                    logger.warning("Planner attempt %d/%d failed: %s", attempt, max_retries, exc)
                    if attempt < max_retries:
                        if remaining_job_tokens.get() == 0:
                            raise PlannerOutputBudgetError() from exc
                        if budget := job_cost.get():
                            budget.affordable_output()
                        delay = retry_delay * (2 ** (attempt - 1))
                        logger.info("Retrying in %.1fs...", delay)
                        wait = min(delay, _remaining_seconds(deadline, timeout, cancelled))
                        if cancelled is None:
                            time.sleep(wait)
                        elif cancelled.wait(wait):
                            raise PlannerCancelledError() from exc
                finally:
                    usage = job_token_usage.get()
                    if usage is not None:
                        for key, count in usage.model_dump(exclude_none=True).items():
                            span.set_attribute(f"cad.planner.token_usage.{key}", count)

            raise PlannerRetryExhaustedError(max_retries, last_error)

        return _run_with_timeout(run_attempts, timeout, cancelled)
