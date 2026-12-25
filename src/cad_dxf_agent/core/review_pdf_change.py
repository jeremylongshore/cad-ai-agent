"""Compare verified loose measurements or replay an existing PDF change."""

from pathlib import Path
from typing import Literal, cast

from .pdf_measure import UNITS, Unit, read_evidence_json, read_measurement
from .pdf_quantity_change import PdfQuantityChange, compare_pdf_measurements
from .review import MAX_SOURCE, ReviewError, ReviewRequest, check_files, operation


class PdfChangeRequest(ReviewRequest):
    kind: Literal["pdf_change"] = "pdf_change"
    before_source: Path
    after_source: Path
    before_calibration: Path
    after_calibration: Path
    change: Path | None = None
    before: Path | None = None
    after: Path | None = None
    scope: str | None = None
    unit: Unit | None = None
    decimals: int | None = None


@operation
def verify_change(request: PdfChangeRequest) -> PdfQuantityChange:
    check_files(request.before_source, request.after_source, limit=MAX_SOURCE)
    check_files(
        request.before_calibration,
        request.after_calibration,
        request.change,
        request.before,
        request.after,
    )
    saved = None
    if request.change is not None:
        if any(
            item is not None
            for item in (
                request.before,
                request.after,
                request.unit,
                request.scope,
                request.decimals,
            )
        ):
            raise ValueError("A saved change supplies its own measurements, scope and units.")
        saved = PdfQuantityChange.model_validate(read_evidence_json(request.change))
        unit = saved.unit.removesuffix("2")
        if unit not in UNITS:
            raise ValueError("unknown comparison unit")
        before, after, scope, decimals = saved.before, saved.after, saved.scope, saved.decimals
    else:
        if (
            request.before is None
            or request.after is None
            or request.scope is None
            or request.unit is None
        ):
            raise ValueError("Choose both measurements, a scope and an output unit.")
        before, after = read_measurement(request.before), read_measurement(request.after)
        scope, decimals, unit = (
            request.scope,
            2 if request.decimals is None else request.decimals,
            request.unit,
        )
    change = compare_pdf_measurements(
        before,
        after,
        before_source=request.before_source,
        after_source=request.after_source,
        before_calibration=request.before_calibration,
        after_calibration=request.after_calibration,
        unit=cast(Unit, unit),
        scope=scope,
        decimals=decimals,
    )
    if saved is not None and saved != change:
        raise ReviewError(
            "changed", "saved quantity change differs from the source-verified comparison"
        )
    return change
