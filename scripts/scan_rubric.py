"""Independent ground truth for manual registration of a displayed PDF comment."""

import math
from pathlib import Path
from typing import Literal

from pydantic import Field, StrictBool
from scripts.check_revision_corpus import Record
from shapely.geometry import Polygon

from cad_dxf_agent.core.redline_location import locate_redline
from cad_dxf_agent.core.sheet_manifest import drawing_snapshot
from cad_dxf_agent.models.pdf_page import LabelRegion, Point, Rectangle


class ScanRubric(Record):
    slot: int = Field(strict=True, ge=0)
    skew_degrees: float = Field(strict=True, ge=-90, le=90, allow_inf_nan=False)
    scale_count: int = Field(strict=True, ge=0)
    title_region: Rectangle | None
    repeated_detail: StrictBool
    conflicting_inset: StrictBool
    unreadable: StrictBool
    decision: Literal["locate", "abstain"]
    model_corners: tuple[Point, Point, Point, Point] | None


def page_bounds(snapshot: Path, page_number: int) -> tuple[int, Rectangle, bool]:
    # PDFium's media box getter can substitute Letter for inherited page sizes.
    # Read the inherited boxes as in the sheet manifest, without rendering other pages.
    try:
        import pdfplumber

        with pdfplumber.open(snapshot, pages=[page_number]) as pdf:
            page = pdf.pages[0].page_obj
            mx, my, right, top = page.mediabox
            cx, cy, cr, ct = page.cropbox
            bounds = max(mx, cx), max(my, cy), min(right, cr), min(top, ct)
            return page.rotate, bounds, bounds != (mx, my, right, top)
    except Exception as exc:
        # PDF readers raise different exceptions for malformed or encrypted inputs.
        raise ValueError("Cannot inspect the selected page.") from exc


def inspect_page(
    rubric: ScanRubric, sheet: Path, page_number: int, model: Path, inputs: dict, unit: str
) -> dict:
    """Validate the reference in the original frame. Never use an automatic fit as truth."""
    with drawing_snapshot(sheet) as (snapshot, sha):
        if sha != inputs["sheet"]:
            raise ValueError("Sheet changed.")
        rotation, bounds, cropped = page_bounds(snapshot, page_number)
        # Empty controls read the real comment and native units without matching labels.
        actual = locate_redline(snapshot, model, page_number, rubric.slot, controls=[])
    if (
        actual.frame.source_sha256 != sha
        or actual.drawing_sha256 != inputs["model"]
        or actual.model_unit != unit
        or rotation not in (0, 90, 180, 270)
    ):
        raise ValueError("Registration sources, rotation or native unit differ.")
    width, height = bounds[2] - bounds[0], bounds[3] - bounds[1]
    if rotation in (90, 270):
        width, height = height, width
    if not (
        math.isclose(width, actual.frame.width, abs_tol=0.001, rel_tol=1e-6)
        and math.isclose(height, actual.frame.height, abs_tol=0.001, rel_tol=1e-6)
    ):
        raise ValueError("Inconsistent PDF page frame.")
    if rubric.title_region is not None:
        LabelRegion(frame=actual.frame, field="sheet_title", region=rubric.title_region)
    if rubric.conflicting_inset and rubric.scale_count < 2:
        raise ValueError("Conflicting scales require at least two scales.")
    if rubric.decision == "locate":
        corners = rubric.model_corners
        if not corners or rubric.unreadable or not actual.markup.region:
            raise ValueError("Missing registration reference.")
        shape = Polygon(corners)
        if (
            not shape.is_valid
            or not math.isfinite(shape.area)
            or shape.area <= 0
            or shape.exterior.is_ccw
            or len(set(corners)) != 4
        ):
            raise ValueError("Expected four clockwise native corners.")
    elif rubric.model_corners is not None:
        raise ValueError("Abstention has no reference corners.")
    return {
        "rotation": rotation,
        "cropped": cropped,
        "skew_degrees": rubric.skew_degrees,
        "scale_count": rubric.scale_count,
        "title_present": rubric.title_region is not None,
        "repeated_detail": rubric.repeated_detail,
        "unreadable": rubric.unreadable,
        "conflicting_inset": rubric.conflicting_inset,
    }
