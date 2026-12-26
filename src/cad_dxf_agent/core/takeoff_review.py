"""Portable estimator decisions bound to an original quantity schedule."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from .sheet_manifest import drawing_snapshot
from .takeoff_comparison import (
    ConfirmedUnitSource,
    QuantityDelta,
    TakeoffComparison,
    compare_takeoff,
)

Decision = Literal["accepted", "corrected", "rfi", "reopened"]
Quantity = Annotated[FiniteFloat, Field(ge=0)]


class ReviewAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    row_id: str
    decision: Decision
    reviewer: str = Field(min_length=1)
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    note: str = ""
    minutes: Quantity | None = None
    before: Quantity | None = None
    after: Quantity | None = None

    @model_validator(mode="after")
    def check_decision(self) -> Self:
        if self.recorded_at.utcoffset() is None:
            raise ValueError("Review timestamps must include a time zone")
        if self.decision in ("corrected", "rfi") and not self.note:
            raise ValueError("A correction needs a reason and an RFI needs a question")
        if self.decision == "corrected":
            if self.before is None or self.after is None:
                raise ValueError("A correction requires both before and after quantities")
        elif self.before is not None or self.after is not None:
            raise ValueError("Only a correction may replace quantities")
        return self


def schedule_digest(schedule: TakeoffComparison) -> str:
    data = json.dumps(
        schedule.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(data.encode()).hexdigest()


@dataclass(frozen=True)
class QuantityPageIndex:
    rows: list[QuantityDelta]
    rows_per_page: ClassVar[int] = 16

    @property
    def index_pages(self) -> int:
        return max(1, (len(self.rows) + self.rows_per_page - 1) // self.rows_per_page)

    def before_page(self, position: int) -> int:
        return self.index_pages + 2 * position + 1


class QuantityReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_version: Literal[1, 2] = 1
    schedule: TakeoffComparison
    schedule_sha256: str
    actions: list[ReviewAction] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_history(self) -> Self:
        if self.schedule_sha256 != schedule_digest(self.schedule):
            raise ValueError("The original quantity schedule has changed")
        ids = (
            self.schedule.before.sha256,
            self.schedule.after.sha256,
            *(r.row_id for r in self.schedule.rows),
        )
        if any(re.fullmatch("[0-9a-f]{64}", key) is None for key in ids):
            raise ValueError("Invalid source hash or row ID in the quantity schedule")
        rows = {r.row_id: r for r in self.schedule.rows}
        if len(rows) != len(self.schedule.rows):
            raise ValueError("Duplicate quantity row ID")
        current: dict[str, ReviewAction] = {}
        for action in self.actions:
            row = rows.get(action.row_id)
            if row is None:
                raise ValueError("Review decision refers to an unknown quantity row")
            if action.decision == "accepted" and (row.delta is None or row.status == "review"):
                raise ValueError("An unavailable measurement requires a correction or RFI")
            if action.decision == "reopened":
                prior = current.get(action.row_id)
                if prior is None or prior.decision == "reopened":
                    raise ValueError("This row is already pending review")
            if action.decision == "corrected":
                for quantity in (action.before, action.after):
                    assert quantity is not None
                    places = 0 if row.unit == "ea" else 2
                    if round(quantity, places) != quantity:
                        raise ValueError(
                            f"Corrected quantities in {row.unit} allow {places} decimal places"
                        )
            current[action.row_id] = action
        return self

    def find_row(self, prefix: str) -> QuantityDelta:
        rows = [r for r in self.schedule.rows if r.row_id.startswith(prefix.lower())]
        if not rows or not prefix:
            raise ValueError(f"Unknown row ID {prefix!r}")
        if len(rows) != 1:
            raise ValueError(f"Ambiguous row ID {prefix!r}; supply more characters")
        return rows[0]

    @classmethod
    def from_schedule(cls, schedule: TakeoffComparison) -> Self:
        return cls(review_version=2, schedule=schedule, schedule_sha256=schedule_digest(schedule))

    def record(self, action: ReviewAction) -> QuantityReview:
        return QuantityReview(
            review_version=self.review_version,
            schedule=self.schedule,
            schedule_sha256=self.schedule_sha256,
            actions=[*self.actions, action],
        )

    def page_index(self) -> QuantityPageIndex:
        reviewed = self.latest()
        return QuantityPageIndex(
            [
                row
                for row in self.schedule.rows
                if row.status != "unchanged" or row.row_id in reviewed
            ]
        )

    def latest(self) -> dict[str, ReviewAction]:
        return {action.row_id: action for action in self.actions}


def load_review(path: Path) -> QuantityReview:
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError("Expected a quantity schedule or review JSON object")
    if "review_version" in data:
        return QuantityReview.model_validate(data)
    schedule = TakeoffComparison.model_validate(data)
    return QuantityReview.from_schedule(schedule)


@contextmanager
def verified_source_drawings(
    review: QuantityReview, before: Path, after: Path
) -> Iterator[tuple[Path, Path]]:
    """Remeasure the frozen schedule and keep its exact source bytes available to the caller."""
    schedule = review.schedule
    for path in (before, after):
        if path.suffix.lower() != ".dxf":
            raise ValueError(f"{path.name}: expected a DXF for quantity verification")
    with (
        drawing_snapshot(before) as (first, old_hash),
        drawing_snapshot(after) as (second, new_hash),
    ):
        for path, digest, expected in (
            (before, old_hash, schedule.before.sha256),
            (after, new_hash, schedule.after.sha256),
        ):
            if digest != expected:
                raise ValueError(f"{path.name}: source hash differs from the quantity schedule")
        fresh = compare_takeoff(
            first,
            second,
            unit=schedule.unit,
            join_mm=schedule.join_mm,
            version=schedule.version,
            before_confirmation=schedule.before.unit_confirmation
            if isinstance(schedule.before, ConfirmedUnitSource)
            else None,
            after_confirmation=schedule.after.unit_confirmation
            if isinstance(schedule.after, ConfirmedUnitSource)
            else None,
        )
        # The recipient may rename either file. Its bytes identify the source.
        fresh.before.filename = schedule.before.filename
        fresh.after.filename = schedule.after.filename
        if schedule_digest(fresh) != review.schedule_sha256:
            raise ValueError("The source drawings do not reproduce the saved quantity schedule")
        yield first, second


def reviewed_amounts(
    row: QuantityDelta, action: ReviewAction | None
) -> tuple[float | None, float | None, float | None]:
    if action is not None and action.decision == "accepted":
        return row.before, row.after, row.delta
    if action is not None and action.decision == "corrected":
        assert action.before is not None and action.after is not None
        delta = Decimal(str(action.after)) - Decimal(str(action.before))
        return action.before, action.after, float(delta)
    return None, None, None
