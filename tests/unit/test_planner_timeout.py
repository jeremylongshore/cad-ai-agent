"""Tests for planner timeout enforcement."""

from __future__ import annotations

import time
from asyncio import CancelledError
from threading import BoundedSemaphore
from unittest.mock import Mock, patch

import pytest

from cad_dxf_agent.llm import planner
from cad_dxf_agent.llm.errors import PlannerTimeoutError, PlannerWorkerStoppedError
from cad_dxf_agent.llm.providers import PlannerProvider
from cad_dxf_agent.models.ops_schema import ChangeSet


class SlowProvider(PlannerProvider):
    """Mock provider that sleeps longer than timeout."""

    def __init__(self, delay: float = 5.0) -> None:
        self._delay = delay

    @property
    def name(self) -> str:
        return "slow-mock"

    @property
    def requires_api_key(self) -> bool:
        return False

    def plan(
        self,
        prompt: str,
        drawing_context: dict,
        conversation_history: list[dict] | None = None,
    ) -> ChangeSet:
        time.sleep(self._delay)
        return ChangeSet(prompt=prompt)


class FastProvider(PlannerProvider):
    """Mock provider that returns immediately."""

    @property
    def name(self) -> str:
        return "fast-mock"

    @property
    def requires_api_key(self) -> bool:
        return False

    def plan(
        self,
        prompt: str,
        drawing_context: dict,
        conversation_history: list[dict] | None = None,
    ) -> ChangeSet:
        return ChangeSet(prompt=prompt, operations=[])


class TestPlannerTimeout:
    def test_timeout_fires_on_slow_provider(self, monkeypatch):
        monkeypatch.setattr(planner.settings, "planner_timeout", 1)
        provider = SlowProvider(delay=10.0)
        with pytest.raises(PlannerTimeoutError) as exc_info:
            planner.run_planner("test", {}, provider=provider)
        assert exc_info.value.timeout_seconds == 1

    def test_fast_provider_returns_normally(self):
        provider = FastProvider()
        result = planner.run_planner("test", {}, provider=provider)
        assert isinstance(result, ChangeSet)
        assert result.prompt == "test"

    def test_timeout_error_message(self):
        err = PlannerTimeoutError(30)
        assert "30s" in str(err)
        assert err.timeout_seconds == 30

    def test_timeout_error_custom_message(self):
        err = PlannerTimeoutError(10, "custom message")
        assert str(err) == "custom message"

    @patch("cad_dxf_agent.llm.planner.settings")
    def test_run_planner_uses_timeout_setting(self, mock_settings):
        """Verify run_planner reads timeout from settings."""
        mock_settings.planner_timeout = 60
        mock_settings.planner_max_retries = 1
        mock_settings.planner_retry_delay = 0.0
        mock_settings.llm_provider = "mock"

        from cad_dxf_agent.llm.planner import run_planner

        # Should succeed with fast mock provider
        result = run_planner("test prompt", {}, provider=FastProvider())
        assert isinstance(result, ChangeSet)


def test_expired_calls_keep_their_slots_until_the_provider_finishes(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    monkeypatch.setattr(planner.settings, "planner_timeout", 1)
    monkeypatch.setattr(planner, "_provider_slots", BoundedSemaphore(1))
    entered = Event()
    release = Event()
    finished = Event()

    class WaitingProvider(FastProvider):
        def plan(self, prompt, drawing_context, conversation_history=None):
            entered.set()
            release.wait()
            finished.set()
            return ChangeSet(prompt=prompt)

    with ThreadPoolExecutor(max_workers=1) as caller:
        future = caller.submit(planner.run_planner, "first", {}, WaitingProvider())
        try:
            assert entered.wait(4)
            with pytest.raises(PlannerTimeoutError):
                future.result(timeout=4)
            assert not finished.is_set()
            # A timed-out call must not start another model request while saturated.
            with patch.object(FastProvider, "plan") as extra:
                with pytest.raises(PlannerTimeoutError):
                    planner.run_planner("second", {}, FastProvider())
                extra.assert_not_called()
        finally:
            release.set()
    assert planner.run_planner("third", {}, FastProvider()).prompt == "third"
    assert finished.is_set()


@pytest.mark.parametrize("retry_kind", ["transport", "correction", "backoff"])
def test_retries_and_corrections_share_one_deadline(monkeypatch, sample_context, retry_kind):
    from types import SimpleNamespace

    from cad_dxf_agent.models.config_schema import RuleConfig
    from cad_dxf_agent.models.ops_schema import EditOperation, OpType

    # Advance just the planner clock, leaving thread scheduling and pytest's clock intact.
    elapsed = 0.0
    prompts = []

    def advance(seconds):
        nonlocal elapsed
        elapsed += seconds

    monkeypatch.setattr(planner, "time", SimpleNamespace(monotonic=lambda: elapsed, sleep=advance))
    monkeypatch.setattr(planner.settings, "planner_timeout", 1)
    monkeypatch.setattr(planner.settings, "planner_max_retries", 2)
    monkeypatch.setattr(planner.settings, "planner_max_validation_retries", 2)
    monkeypatch.setattr(
        planner.settings, "planner_retry_delay", 5 if retry_kind == "backoff" else 0
    )

    class SlowRetry(FastProvider):
        def plan(self, prompt, drawing_context, conversation_history=None):
            prompts.append(prompt)
            advance(0.6)
            if len(prompts) == 1:
                if retry_kind != "correction":
                    raise RuntimeError("temporary endpoint failure")
                missing = EditOperation(
                    op_type=OpType.MOVE_ENTITY, target_handle="FFFF", params={"dx": 1, "dy": 0}
                )
                return ChangeSet(prompt=prompt, operations=[missing])
            return ChangeSet(prompt=prompt)

    with pytest.raises(PlannerTimeoutError) as error:
        planner.run_planner(
            "annotate the archive",
            {},
            SlowRetry(),
            context=sample_context,
            rule_config=RuleConfig(),
        )
    assert error.value.timeout_seconds == 1
    if retry_kind == "backoff":
        assert len(prompts) == 1
        assert elapsed == pytest.approx(1)
    else:
        assert len(prompts) == 2
        if retry_kind == "correction":
            assert "rejected by validation" in prompts[1]


def test_provider_startup_consumes_the_job_deadline(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    entered, release = Event(), Event()
    late_provider = Mock(spec=FastProvider)

    def slow_setup(**kwargs):
        entered.set()
        assert release.wait(5)
        return late_provider

    monkeypatch.setattr(planner, "get_provider", slow_setup)
    monkeypatch.setattr(planner.settings, "planner_timeout", 1)
    monkeypatch.setattr(planner, "_provider_slots", BoundedSemaphore(1))
    with ThreadPoolExecutor(max_workers=1) as caller:
        job = caller.submit(planner.run_planner, "annotate this plan", {})
        try:
            assert entered.wait(2)
            with pytest.raises(PlannerTimeoutError):
                job.result(timeout=3)
            assert not planner._provider_slots.acquire(blocking=False)
        finally:
            release.set()
    assert planner.run_planner("next", {}, FastProvider()).prompt == "next"
    late_provider.plan.assert_not_called()


def test_startup_failure_reaches_caller_and_releases_slot(monkeypatch):
    failure = TimeoutError("provider setup")

    def failed_setup(**kwargs):
        raise failure

    monkeypatch.setattr(planner, "_provider_slots", BoundedSemaphore(1))
    monkeypatch.setattr(planner, "get_provider", failed_setup)
    with pytest.raises(type(failure)) as exc:
        planner.run_planner("annotate this plan", {})
    assert exc.value is failure
    assert planner.run_planner("next", {}, FastProvider()).prompt == "next"


@pytest.mark.parametrize(
    "failure", [SystemExit(3), KeyboardInterrupt(), GeneratorExit(), CancelledError()]
)
@pytest.mark.parametrize("phase", ["setup", "plan"])
def test_stopped_plugin_releases_slot_and_leaves_caller_running(monkeypatch, failure, phase):
    provider = Mock(spec=FastProvider)
    provider.name = "interrupted"
    provider.plan.side_effect = failure
    factory = Mock(return_value=provider)
    if phase == "setup":
        factory.side_effect = failure
    monkeypatch.setattr(planner, "get_provider", factory)
    monkeypatch.setattr(planner, "_provider_slots", BoundedSemaphore(1))

    with pytest.raises(PlannerWorkerStoppedError):
        planner.run_planner("annotate this plan", {})
    assert factory.call_count == 1
    assert provider.plan.call_count == (phase == "plan")
    assert planner.run_planner("next", {}, FastProvider()).prompt == "next"


def test_model_retry_reuses_configured_provider(monkeypatch, tmp_path):

    provider = Mock(spec=FastProvider)
    provider.name = "test"
    provider.plan.side_effect = [OSError("temporary"), ChangeSet(prompt="done")]
    factory = Mock(return_value=provider)
    monkeypatch.setattr(planner, "get_provider", factory)
    monkeypatch.setattr(planner.settings, "planner_max_retries", 2)
    monkeypatch.setattr(planner.settings, "planner_retry_delay", 0)
    image = tmp_path / "view.png"
    result = planner.run_planner("annotate this plan", {}, image_path=image, request_class="add")
    assert result.prompt == "done"
    factory.assert_called_once_with(image_path=image, request_class="add")
    assert provider.plan.call_count == 2


@pytest.mark.parametrize("phase", ["admission", "startup", "backoff", "correction"])
def test_stop_interrupts_waits_and_prevents_further_requests(monkeypatch, sample_context, phase):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from cad_dxf_agent.llm.errors import PlannerCancelledError
    from cad_dxf_agent.models.config_schema import RuleConfig
    from cad_dxf_agent.models.ops_schema import EditOperation, OpType

    entered, release = Event(), Event()

    class Stop(Event):
        def wait(self, timeout=None):
            if phase == "backoff":
                entered.set()
            return super().wait(timeout)

    class Slots(BoundedSemaphore):
        def acquire(self, *args, **kwargs):
            if phase == "admission" and kwargs.get("timeout"):
                entered.set()
            return super().acquire(*args, **kwargs)

    stop, slots = Stop(), Slots(1)
    if phase == "admission":
        slots.acquire()
    monkeypatch.setattr(planner, "_provider_slots", slots)
    monkeypatch.setattr(planner.settings, "planner_max_retries", 2)
    monkeypatch.setattr(planner.settings, "planner_retry_delay", 30)
    monkeypatch.setattr(planner.settings, "planner_timeout", 60)
    monkeypatch.setattr(planner.settings, "planner_max_validation_retries", 2)

    def respond(prompt, *_):
        if phase == "backoff":
            raise RuntimeError("synthetic upstream error")
        missing = EditOperation(
            op_type=OpType.MOVE_ENTITY, target_handle="FFFF", params={"dx": 1, "dy": 0}
        )
        return ChangeSet(prompt=prompt, operations=[missing])

    provider = FastProvider()
    requests = Mock(side_effect=respond)
    monkeypatch.setattr(provider, "plan", requests)

    def load(**_):
        if phase == "startup":
            entered.set()
            assert release.wait(5)
        return provider

    validate = planner.validate_changeset

    def check(*args):
        if phase == "correction":
            entered.set()
            assert release.wait(5)
        return validate(*args)

    monkeypatch.setattr(planner, "get_provider", load)
    monkeypatch.setattr(planner, "validate_changeset", check)
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(
            planner.run_planner,
            "move the first line east",
            {},
            context=sample_context,
            rule_config=RuleConfig(),
            cancelled=stop,
        )
        try:
            assert entered.wait(3)
            stop.set()
            with pytest.raises(PlannerCancelledError):
                pending.result(timeout=2)
        finally:
            release.set()
            if phase == "admission":
                slots.release()
    assert slots.acquire(timeout=2)
    slots.release()
    assert requests.call_count == (1 if phase in ("backoff", "correction") else 0)
