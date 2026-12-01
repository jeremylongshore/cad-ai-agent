"""Tests for planner timeout enforcement."""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest

from cad_dxf_agent.llm.errors import PlannerTimeoutError
from cad_dxf_agent.llm.planner import _call_with_timeout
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
    def test_timeout_fires_on_slow_provider(self):
        provider = SlowProvider(delay=10.0)
        with pytest.raises(PlannerTimeoutError) as exc_info:
            _call_with_timeout(provider, "test", {}, timeout=1)
        assert exc_info.value.timeout_seconds == 1

    def test_fast_provider_returns_normally(self):
        provider = FastProvider()
        result = _call_with_timeout(provider, "test", {}, timeout=5)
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
    from threading import BoundedSemaphore, Event

    from cad_dxf_agent.llm import planner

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
        future = caller.submit(_call_with_timeout, WaitingProvider(), "first", {}, 1)
        try:
            assert entered.wait(4)
            with pytest.raises(PlannerTimeoutError):
                future.result(timeout=4)
            assert not finished.is_set()
            # A timed-out call must not start another model request while saturated.
            with patch.object(FastProvider, "plan") as extra:
                with pytest.raises(PlannerTimeoutError):
                    _call_with_timeout(FastProvider(), "second", {}, timeout=0)
                extra.assert_not_called()
        finally:
            release.set()
    assert _call_with_timeout(FastProvider(), "third", {}, timeout=4).prompt == "third"
    assert finished.is_set()
