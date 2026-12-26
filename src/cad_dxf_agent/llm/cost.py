"""Per-edit reservations for endpoints with a hard billable input ceiling."""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass

from ..settings import CostPolicy
from .errors import PlannerCostBudgetError, PlannerUsageError

_PICODOLLARS_PER_USD = 10**12


def dollars(amount: int) -> str:
    whole, fraction = divmod(amount, _PICODOLLARS_PER_USD)
    return f"{whole}.{fraction:012d}".rstrip("0").rstrip(".")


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
