"""Price a reproduced DXF schedule without changing measurements or inferring purchases."""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from typing import Annotated, Literal

from pydantic import StringConstraints

from .price_book import (
    Currency,
    Digest,
    Label,
    PriceBook,
    PriceMap,
    Record,
    ResolvedPrice,
    Version,
    dimension,
)
from .takeoff_review import QuantityReview, reviewed_amounts

# Exact tenths of a millimetre. Squaring the ratio converts area rates.
_LENGTH = {"mm": 10, "cm": 100, "m": 10000, "in": 254, "ft": 3048, "yd": 9144}
_CENT = Decimal("0.01")
_PERCENT = Decimal("100")
Percent = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,3})(\.[0-9]{1,4})?$")]


class PricingPolicy(Record):
    as_of: date
    waste_percent: Percent = "0"
    markup_percent: Percent = "0"


class Amounts(Record):
    baseline: Decimal
    revised: Decimal
    delta: Decimal

    @classmethod
    def pair(cls, before: Decimal, after: Decimal) -> Amounts:
        return cls(baseline=before, revised=after, delta=after - before)


class Extension(Record):
    rate_quantity: Amounts
    base: Amounts
    waste_allowance: Amounts
    markup: Amounts
    amount: Amounts


class PricedLine(Record):
    rate: ResolvedPrice
    decision: Literal["pending", "accepted", "corrected", "rfi", "reopened"]
    reviewed_quantity: Amounts | None
    extension: Extension | None


class Estimate(Record):
    version: Version = 1
    operation: Literal["takeoff.price"] = "takeoff.price"
    policy: PricingPolicy
    book_sha256: Digest
    mapping_sha256: Digest
    region: Label
    currency: Currency
    review: QuantityReview
    lines: tuple[PricedLine, ...]
    unpriced_rows: int
    coverage_warnings: tuple[str, ...]
    status: Literal["complete", "incomplete"]
    priced_subtotal: Amounts | None
    total: Amounts | None


def _convert(quantity: Decimal, source: str, target: str) -> Decimal:
    power = dimension(source)
    if power == 0 or source == target:
        return quantity
    numerator = _LENGTH[source.removeprefix("sq_")]
    denominator = _LENGTH[target.removeprefix("sq_")]
    if power == 2:
        numerator *= numerator
        denominator *= denominator
    return (quantity * numerator / denominator).quantize(Decimal("1e-12"))


def _extend(quantities: Amounts, rate: ResolvedPrice, policy: PricingPolicy) -> Extension:
    price = rate.price
    assert price is not None

    def side(value: Decimal) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
        qty = _convert(value, rate.binding.unit, price.unit)
        base = (qty * Decimal(price.rate)).quantize(_CENT)
        waste = (base * Decimal(policy.waste_percent) / _PERCENT).quantize(_CENT)
        markup = ((base + waste) * Decimal(policy.markup_percent) / _PERCENT).quantize(_CENT)
        return qty, base, waste, markup, base + waste + markup

    before, after = side(quantities.baseline), side(quantities.revised)
    return Extension(
        rate_quantity=Amounts.pair(before[0], after[0]),
        base=Amounts.pair(before[1], after[1]),
        waste_allowance=Amounts.pair(before[2], after[2]),
        markup=Amounts.pair(before[3], after[3]),
        amount=Amounts.pair(before[4], after[4]),
    )


def price_takeoff(
    review: QuantityReview, book: PriceBook, mapping: PriceMap, policy: PricingPolicy
) -> Estimate:
    """Apply the latest decisions to all rows, including unchanged and excluded quantities."""
    rates = mapping.resolve(review, book, policy.as_of)
    decisions = review.latest()
    lines = []
    amounts = []
    warnings = []
    for label, source in (("baseline", review.schedule.before), ("revised", review.schedule.after)):
        if (
            source.room_warnings
            or source.unmeasured_model_entities
            or source.unsupported_types_in_file
        ):
            warnings.append(
                f"{label}: inspect unmeasured entities, unsupported types and room warnings"
            )
    if not rates:
        warnings.append("No quantity rows")
    # Isolate calculations from the caller's rounding mode and precision.
    with localcontext(Context(prec=64, rounding=ROUND_HALF_UP)):
        for row, rate in zip(review.schedule.rows, rates, strict=True):
            action = decisions.get(row.row_id)
            before, after, _ = reviewed_amounts(row, action)
            quantities = None
            extension = None
            if before is not None and after is not None:
                quantities = Amounts.pair(Decimal(str(before)), Decimal(str(after)))
                if rate.price is not None:
                    extension = _extend(quantities, rate, policy)
                    amounts.append(extension.amount)
            lines.append(
                PricedLine(
                    rate=rate,
                    decision=action.decision if action else "pending",
                    reviewed_quantity=quantities,
                    extension=extension,
                )
            )
        subtotal = None
        if amounts:
            subtotal = Amounts.pair(
                sum((a.baseline for a in amounts), Decimal(0)),
                sum((a.revised for a in amounts), Decimal(0)),
            )
    unpriced = len(lines) - len(amounts)
    complete = not unpriced and not warnings
    return Estimate(
        policy=policy,
        book_sha256=hashlib.sha256(book.model_dump_json().encode()).hexdigest(),
        mapping_sha256=hashlib.sha256(mapping.model_dump_json().encode()).hexdigest(),
        region=book.region,
        currency=book.currency,
        review=review,
        lines=tuple(lines),
        unpriced_rows=unpriced,
        coverage_warnings=tuple(warnings),
        status="complete" if complete else "incomplete",
        priced_subtotal=subtotal,
        total=subtotal if complete else None,
    )
