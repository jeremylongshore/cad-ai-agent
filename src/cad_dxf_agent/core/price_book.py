"""Dated local unit prices and estimator-selected schedule bindings."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .takeoff_engine import TAKEOFF_UNITS
from .takeoff_review import QuantityReview

Version = Annotated[int, Field(strict=True, ge=1, le=1)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
Rate = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,11})(\.[0-9]{1,8})?$")]
Availability = Literal["current", "unmapped", "missing", "expired", "future", "gap"]


def read_json(path: Path) -> str:
    """Prevent an ambiguous document from silently replacing a price or binding."""

    def unique(fields: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in fields:
            if key in result:
                raise ValueError(f"{path.name}: duplicate field {key!r}")
            result[key] = value
        return result

    text = path.read_text(encoding="utf-8-sig")
    json.loads(text, object_pairs_hook=unique)
    return text


def dimension(unit: str) -> int:
    if unit == "ea":
        return 0
    if unit in TAKEOFF_UNITS:
        return 1
    if unit.startswith("sq_") and unit[3:] in TAKEOFF_UNITS:
        return 2
    raise ValueError(f"Unsupported pricing unit: {unit}")


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class UnitPrice(Record):
    code: Label
    scope: Label
    unit: str
    currency: Currency
    rate: Rate
    effective: date
    expires: date | None = None
    source: Label

    @model_validator(mode="after")
    def check_period(self) -> Self:
        dimension(self.unit)
        if self.expires and self.expires < self.effective:
            raise ValueError(f"{self.code}: expiry precedes the effective date")
        return self


class PriceBook(Record):
    version: Version
    region: Label
    currency: Currency
    prices: tuple[UnitPrice, ...]

    def index(self) -> dict[str, list[UnitPrice]]:
        groups: dict[str, list[UnitPrice]] = defaultdict(list)
        for price in self.prices:
            groups[price.code].append(price)
        for periods in groups.values():
            periods.sort(key=lambda p: p.effective)
        return groups

    @model_validator(mode="after")
    def check_prices(self) -> Self:
        for code, periods in self.index().items():
            previous = None
            for price in periods:
                if price.currency != self.currency:
                    raise ValueError(f"{code}: mixed currencies in price book")
                if previous:
                    if (price.scope, price.unit) != (previous.scope, previous.unit):
                        raise ValueError(f"{code}: conflicting scope or unit")
                    if not previous.expires or price.effective <= previous.expires:
                        raise ValueError(f"{code}: overlapping price periods")
                previous = price
        return self


class Binding(Record):
    row_id: Digest
    scope: str
    unit: str
    code: Label | None


class ResolvedPrice(Record):
    binding: Binding
    availability: Availability
    price: UnitPrice | None


class PriceMap(Record):
    version: Version
    schedule_sha256: Digest
    rows: tuple[Binding, ...]

    @classmethod
    def template(cls, review: QuantityReview) -> Self:
        return cls(
            version=1,
            schedule_sha256=review.schedule_sha256,
            rows=tuple(
                Binding(row_id=r.row_id, scope=r.scope, unit=r.unit, code=None)
                for r in review.schedule.rows
            ),
        )

    def resolve(self, review: QuantityReview, book: PriceBook, as_of: date) -> list[ResolvedPrice]:
        if self.schedule_sha256 != review.schedule_sha256:
            raise ValueError("Mapping belongs to a different quantity schedule")
        by_id = {row.row_id: row for row in self.rows}
        if len(by_id) != len(self.rows):
            raise ValueError("Duplicate row in price mapping")
        if by_id.keys() != {r.row_id for r in review.schedule.rows}:
            raise ValueError("Map every schedule row exactly once. Use null for unmapped items")
        prices = book.index()
        result = []
        for row in review.schedule.rows:
            binding = by_id[row.row_id]
            if (binding.scope, binding.unit) != (row.scope, row.unit):
                raise ValueError(f"{row.scope}: scope or unit changed in mapping")
            periods = prices.get(binding.code, []) if binding.code is not None else []
            if periods and dimension(periods[0].unit) != dimension(row.unit):
                raise ValueError(
                    f"{row.scope}: incompatible units {row.unit} and {periods[0].unit}"
                )
            price = next(
                (
                    p
                    for p in periods
                    if p.effective <= as_of and (p.expires is None or as_of <= p.expires)
                ),
                None,
            )
            status: Availability
            if price:
                status = "current"
            elif binding.code is None:
                status = "unmapped"
            elif not periods:
                status = "missing"
            elif as_of < periods[0].effective:
                status = "future"
            elif periods[-1].expires is not None and as_of > periods[-1].expires:
                status = "expired"
            else:
                status = "gap"
            result.append(ResolvedPrice(binding=binding, availability=status, price=price))
        return result
