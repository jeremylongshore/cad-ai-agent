"""Source-verified quantity changes for a reviewer-selected scope on two PDF revisions."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, localcontext
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .pdf_measure import (
    AreaMeasurement,
    Measurement,
    Unit,
    measurement_unit,
    replay_trace,
    verified_measurement,
)
from .review import ReviewError


class PdfQuantityChange(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    version: Literal[1]
    scope: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    unit: str
    decimals: Annotated[int, Field(strict=True, ge=0, le=6)]
    before: Measurement
    after: Measurement
    before_quantity: Decimal
    after_quantity: Decimal
    delta: Decimal


def _verified_value(
    side: Literal["before", "after"],
    report: Measurement,
    source: Path,
    calibration: Path,
    unit: Unit,
) -> Decimal:
    try:
        with verified_measurement(report, source, calibration) as (actual, _page):
            if measurement_unit(actual) != unit:
                actual = replay_trace(actual, actual.calibrations, unit)
            value = (
                actual.physical_area
                if isinstance(actual, AreaMeasurement)
                else actual.physical_length
            )
            return Decimal(str(value))
    except (ValueError, OSError) as exc:
        raise ReviewError(side, f"{side}: {exc}") from exc


def compare_pdf_measurements(
    before: Measurement,
    after: Measurement,
    *,
    before_source: Path,
    after_source: Path,
    before_calibration: Path,
    after_calibration: Path,
    scope: str,
    unit: Unit,
    decimals: int = 2,
) -> PdfQuantityChange:
    area = isinstance(before, AreaMeasurement)
    if area != isinstance(after, AreaMeasurement):
        raise ReviewError("mixed", "area and length cannot be compared")
    if not 0 <= decimals <= 6:
        raise ValueError("decimals must be between 0 and 6")
    first = _verified_value("before", before, before_source, before_calibration, unit)
    second = _verified_value("after", after, after_source, after_calibration, unit)
    # Subtract the two displayed quantities so the spreadsheet reconciles exactly.
    step = Decimal(1).scaleb(-decimals)
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, first.adjusted() + decimals + 2, second.adjusted() + decimals + 2)
        first = first.quantize(step, rounding=ROUND_HALF_UP)
        second = second.quantize(step, rounding=ROUND_HALF_UP)
        delta = second - first
    return PdfQuantityChange(
        version=1,
        scope=scope,
        unit=f"{unit}2" if area else unit,
        decimals=decimals,
        before=before,
        after=after,
        before_quantity=first,
        after_quantity=second,
        delta=delta,
    )
