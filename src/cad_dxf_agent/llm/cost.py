"""Per-edit reservations for endpoints with a hard billable input ceiling."""

from __future__ import annotations

import os
import re
from contextvars import ContextVar
from dataclasses import dataclass

from .errors import PlannerCostBudgetError, PlannerUsageError

# Prices in microdollars per million tokens equal picodollars per token.
_MILLION = 1_000_000


def _micros(key: str, value: str) -> int:
    if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,6})?", value):
        raise ValueError(f"{key} requires a nonnegative USD amount with up to six decimals.")
    whole, _, fraction = value.partition(".")
    return int(whole) * _MILLION + int(fraction.ljust(6, "0"))


def dollars(amount: int) -> str:
    whole, fraction = divmod(amount, _MILLION**2)
    return f"{whole}.{fraction:012d}".rstrip("0").rstrip(".")


@dataclass(frozen=True)
class CostPolicy:
    limit: int
    input_ceiling: int
    input_rate: int
    output_rate: int

    @classmethod
    def from_env(cls) -> CostPolicy | None:
        keys = (
            "CAD_LLM_JOB_MAX_USD",
            "CAD_LLM_ENDPOINT_MAX_INPUT_TOKENS",
            "CAD_LLM_INPUT_USD_PER_MILLION",
            "CAD_LLM_OUTPUT_USD_PER_MILLION",
        )
        limit, ceiling, incoming, outgoing = (os.getenv(key) for key in keys)
        if all(value is None for value in (limit, ceiling, incoming, outgoing)):
            return None
        cap = _micros(keys[0], limit or "") * _MILLION
        if cap == 0 and all(v is None for v in (ceiling, incoming, outgoing)):
            return cls(0, 0, 0, 0)
        if ceiling is None or not re.fullmatch(r"[1-9][0-9]{0,11}", ceiling):
            raise ValueError(f"{keys[1]} requires a positive endpoint-enforced token limit.")
        rates = _micros(keys[2], incoming or ""), _micros(keys[3], outgoing or "")
        if not all(rates):
            raise ValueError("Chat input and output prices must be positive.")
        return cls(cap, int(ceiling), *rates)


@dataclass
class EditBudget:
    policy: CostPolicy
    charged: int = 0

    def affordable_output(self) -> int:
        p = self.policy
        inputs = p.input_ceiling * p.input_rate
        available = p.limit - self.charged - inputs
        if available < p.output_rate or not p.limit:
            raise PlannerCostBudgetError()
        return available // p.output_rate

    def reserve(self, requested: int) -> int:
        p = self.policy
        output = min(requested, self.affordable_output())
        self.charged += p.input_ceiling * p.input_rate + output * p.output_rate
        return output

    def settle(self, usage: object, requested: int) -> None:
        """Keep the full reservation for each missing or unusable counter."""
        if not isinstance(usage, dict):
            return
        p = self.policy
        refund = 0
        for key, maximum, rate in (
            ("prompt_tokens", p.input_ceiling, p.input_rate),
            ("completion_tokens", requested, p.output_rate),
        ):
            count = usage.get(key)
            if type(count) is int and count >= 0:
                if count > maximum:
                    raise PlannerUsageError()
                refund += (maximum - count) * rate
        self.charged -= refund


job_cost: ContextVar[EditBudget | None] = ContextVar("job_cost", default=None)
