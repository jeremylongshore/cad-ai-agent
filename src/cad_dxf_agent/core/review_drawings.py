"""Drawing comparisons shared by local commands and the workstation."""

from pathlib import Path
from typing import Literal

from pydantic import Field

from .comparison.sheet_replay import resume_sheet_report
from .comparison.sheets import SheetComparison, match_sheets
from .review import MAX_SOURCE, ReviewError, ReviewRequest, check_files, operation
from .sheet_manifest import LabelEvidenceError, build_manifest
from .takeoff_comparison import SourceUnitConfirmation, TakeoffComparison, compare_takeoff
from .takeoff_engine import DEFAULT_JOIN_MM


class TakeoffRequest(ReviewRequest):
    before: Path
    after: Path
    unit: str
    join_mm: float = DEFAULT_JOIN_MM
    before_confirmation: SourceUnitConfirmation | None = None
    after_confirmation: SourceUnitConfirmation | None = None


@operation
def compare_quantities(request: TakeoffRequest) -> TakeoffComparison:
    check_files(request.before, request.after, limit=MAX_SOURCE)
    return compare_takeoff(
        request.before,
        request.after,
        unit=request.unit,
        join_mm=request.join_mm,
        before_confirmation=request.before_confirmation,
        after_confirmation=request.after_confirmation,
    )


class SheetRequest(ReviewRequest):
    kind: Literal["sheets"] = "sheets"
    before: Path
    after: Path
    before_labels: tuple[Path, ...] = Field(default=(), max_length=1024)
    after_labels: tuple[Path, ...] = Field(default=(), max_length=1024)
    resume: Path | None = None
    # Absent preserves the saved decisions. An explicit empty sequence clears them.
    pairs: tuple[tuple[str, str], ...] | None = Field(default=None, max_length=4096)


@operation
def compare_sheets(request: SheetRequest) -> SheetComparison:
    check_files(request.before, request.after, limit=MAX_SOURCE)
    check_files(request.resume, *request.before_labels, *request.after_labels)
    if request.resume is not None:
        if request.before_labels or request.after_labels:
            raise ValueError("Saved sheet reports supply their own reviewed labels.")
        return resume_sheet_report(request.resume, request.before, request.after, request.pairs)
    try:
        old = build_manifest(request.before, label_files=request.before_labels)
        new = build_manifest(request.after, label_files=request.after_labels)
    except LabelEvidenceError as exc:
        raise ReviewError("sheet", str(exc)) from exc
    return match_sheets(old, new, request.pairs or ())
