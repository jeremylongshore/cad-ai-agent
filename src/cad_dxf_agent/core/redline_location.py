"""Locate a source comment in model XY using independently identifiable plotted text."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from contextlib import closing
from ctypes import c_float, c_int, c_uint
from pathlib import Path
from typing import Generic, Literal, TypeVar

import ezdxf
import numpy as np
from pydantic import BaseModel, Field
from shapely.geometry import MultiPoint, Polygon, box
from shapely.geometry import Point as ShapePoint

from ..models.pdf_page import PageFrame, Point
from .pdf_markups import PdfMarkup, page_markups
from .pdf_measure import open_pdf_page
from .redline_targets import FootprintTarget, footprint_targets
from .sheet_manifest import drawing_snapshot, pdf_display_transform
from .units import drawing_unit_from_document


class ControlLabel(BaseModel):
    label: str
    handle: str
    page_xy: Point
    model_xy: Point
    held_out_error_page_units: float | None = None


class ReviewerPoint(BaseModel):
    page_xy: Point
    model_xy: Point
    held_out_error_page_units: float | None = None


_Control = TypeVar("_Control", ControlLabel, ReviewerPoint)
ControlPairs = list[tuple[Point, Point]]


class _Location(BaseModel, Generic[_Control]):
    schema_version: int
    frame: PageFrame
    markup: PdfMarkup
    drawing_sha256: str
    model_unit: str
    status: Literal["located", "needs_review"] = "needs_review"
    controls: list[_Control] = Field(default_factory=list)
    duplicate_labels: list[str] = Field(default_factory=list)
    max_held_out_error_page_units: float | None = None
    model_corners: tuple[Point, Point, Point, Point] | None = None
    targets: list[FootprintTarget] = Field(default_factory=list)
    unreadable_target_handles: list[str] = Field(default_factory=list)
    message: str = ""


class RedlineLocation(_Location[ControlLabel]):
    schema_version: Literal[1] = 1


class ManualLocation(_Location[ReviewerPoint]):
    schema_version: Literal[2] = 2
    registration_method: Literal["reviewer_points"] = "reviewer_points"


def _page_labels(page, frame: PageFrame) -> dict[str, list[Point]]:
    import pypdfium2 as pdfium
    import pypdfium2.raw as api

    labels: defaultdict[str, list[Point]] = defaultdict(list)
    display = pdfium.PdfMatrix(*pdf_display_transform(page.get_bbox(), page.get_rotation()))

    def painted_text(obj):
        mode = api.FPDFTextObj_GetTextRenderMode(obj)
        channels = [c_uint() for _ in range(4)]
        for modes, color in (
            ((0, 2, 4, 6), api.FPDFPageObj_GetFillColor),
            ((1, 2, 5, 6), api.FPDFPageObj_GetStrokeColor),
        ):
            if mode in modes and color(obj, *channels) and channels[-1].value > 0:
                return True
        return False

    def clip_polygons(obj, transform):
        clip = api.FPDFPageObj_GetClipPath(obj)
        polygons = []
        for path_index in range(api.FPDFClipPath_CountPaths(clip) if clip else 0):
            vertices = []
            count = api.FPDFClipPath_CountPathSegments(clip, path_index)
            if not 3 <= count <= 256:
                return None
            for index in range(count):
                segment = api.FPDFClipPath_GetPathSegment(clip, path_index, index)
                expected = api.FPDF_SEGMENT_LINETO if index else api.FPDF_SEGMENT_MOVETO
                if not segment or api.FPDFPathSegment_GetType(segment) != expected:
                    return None
                x, y = c_float(), c_float()
                if not api.FPDFPathSegment_GetPoint(segment, x, y):
                    return None
                vertices.append(transform.on_point(x.value, y.value))
            polygon = Polygon(vertices)
            if not polygon.is_valid or not polygon.area:
                return None
            polygons.append(polygon)
        return polygons

    def scan(parent, form, transform, parent_clips, depth):
        if depth > 30:
            raise ValueError("PDF form nesting exceeds the registration limit.")
        count = api.FPDFFormObj_CountObjects(parent) if form else api.FPDFPage_CountObjects(parent)
        for index in range(count):
            obj = (
                api.FPDFFormObj_GetObject(parent, index)
                if form
                else api.FPDFPage_GetObject(parent, index)
            )
            kind = api.FPDFPageObj_GetType(obj)
            if kind not in (api.FPDF_PAGEOBJ_FORM, api.FPDF_PAGEOBJ_TEXT):
                continue
            active = c_int()
            get_active = getattr(api, "FPDFPageObj_GetIsActive", None)
            if get_active and get_active(obj, active) and not active.value:
                continue
            matrix = api.FS_MATRIX()
            if not api.FPDFPageObj_GetMatrix(obj, matrix):
                continue
            clips = clip_polygons(obj, transform)
            if clips is None:
                continue
            clips = parent_clips + clips
            local = pdfium.PdfMatrix.from_raw(matrix).multiply(transform)
            if kind == api.FPDF_PAGEOBJ_FORM:
                scan(obj, True, local, clips, depth + 1)
                continue
            if not painted_text(obj):
                continue
            x, y = local.on_point(0, 0)
            if not (0 <= x <= frame.width and 0 <= y <= frame.height):
                continue
            if clips and not all(clip.covers(ShapePoint(x, y)) for clip in clips):
                continue
            size = api.FPDFTextObj_GetText(obj, textpage, None, 0)
            if not 2 < size <= 1026:
                continue
            buffer = (api.FPDF_WCHAR * (size // 2))()
            if api.FPDFTextObj_GetText(obj, textpage, buffer, size) != size:
                continue
            label = bytes(buffer)[:-2].decode("utf-16-le", errors="replace").rstrip()
            if label and label.strip() == label and label.isprintable():
                labels[label].append((x, y))

    with closing(page.get_textpage()) as textpage:
        scan(page, False, display, [], 0)
    return labels


def _fit(report: RedlineLocation | ManualLocation) -> None:
    controls: Sequence[ControlLabel | ReviewerPoint] = report.controls
    manual = isinstance(report, ManualLocation)
    if manual and any(
        not (0 <= c.page_xy[0] <= report.frame.width and 0 <= c.page_xy[1] <= report.frame.height)
        for c in controls
    ):
        report.message = "Each reviewer point must be inside the displayed PDF crop."
        return
    if len(controls) < 4:
        report.message = (
            "Pair at least four distinct PDF and model points."
            if manual
            else "Need four unique shared baseline labels in the PDF view and DXF model."
        )
        return
    page = np.array([complex(x, -y) for x, y in (c.page_xy for c in controls)])
    model = np.array([complex(*c.model_xy) for c in controls])
    hull = MultiPoint([c.page_xy for c in controls]).convex_hull
    if len(set(page)) != len(page) or len(set(model)) != len(model):
        report.message = (
            "Each reviewer point must have its own sheet and model position."
            if manual
            else "Different labels share the same control position."
        )
        return
    left, top, right, bottom = hull.bounds
    diagonal_sq = (right - left) ** 2 + (bottom - top) ** 2
    if diagonal_sq < 16 or hull.area <= 0.01 * diagonal_sq:
        report.message = (
            "Reviewer points must span a two-dimensional area of the sheet."
            if manual
            else "Control labels must span a two-dimensional area of the sheet."
        )
        return

    # Fit page = center + slope * (model - center) with page Y pointing up.
    # For least squares, residual/(1-leverage) is the exact leave-one-out error.
    centered = model - model.mean()
    energy = np.vdot(centered, centered).real
    if not np.isfinite(energy) or energy <= 0:
        report.message = "The native control positions cannot define a stable transformation."
        return
    normalized = centered / np.sqrt(energy)
    model_hull = MultiPoint([(p.real, p.imag) for p in normalized]).convex_hull
    x0, y0, x1, y1 = model_hull.bounds
    if model_hull.area <= 0.01 * ((x1 - x0) ** 2 + (y1 - y0) ** 2):
        report.message = (
            "Reviewer points must span a two-dimensional area of the DXF model."
            if manual
            else "Control labels must span a two-dimensional area of the DXF model."
        )
        return
    slope = np.vdot(centered, page - page.mean()) / energy
    leverage = 1 / len(page) + np.abs(centered) ** 2 / energy
    if not np.isfinite(slope) or abs(slope) == 0 or np.any(1 - leverage < 1e-8):
        report.message = "The native control positions cannot define a stable transformation."
        return
    residuals = np.abs(page - page.mean() - slope * centered) / (1 - leverage)
    error = float(np.max(residuals))
    if not np.isfinite(error):
        report.message = "Control label residuals exceed the numeric range."
        return
    for control, residual in zip(controls, residuals, strict=True):
        control.held_out_error_page_units = float(residual)
    report.max_held_out_error_page_units = error
    if error > 1:
        report.message = (
            "Reviewer points disagree by more than one displayed page unit."
            if manual
            else "Control labels disagree by more than one displayed page unit."
        )
        return
    region = report.markup.region
    if region is None or not hull.covers(box(*region)):
        report.message = "The whole comment must lie inside the area enclosed by the controls."
        return
    left, top, right, bottom = region

    def native(x, y) -> Point:
        value = model.mean() + (complex(x, -y) - page.mean()) / slope
        return float(value.real), float(value.imag)

    report.model_corners = (
        native(left, top),
        native(right, top),
        native(right, bottom),
        native(left, bottom),
    )
    if len(set(report.model_corners)) != 4 or not Polygon(report.model_corners).is_valid:
        report.model_corners = None
        report.message = "The mapped corners collapse at the precision of the native coordinates."
        return
    report.status = "located"
    report.message = "Comment corners mapped to model XY, clockwise from the displayed top left."


def locate_redline(
    pdf: Path,
    drawing: Path,
    page_number: int,
    slot: int,
    controls: ControlPairs | ManualLocation | None = None,
) -> RedlineLocation | ManualLocation:
    if drawing.suffix.lower() != ".dxf":
        raise ValueError("Choose the original native DXF.")
    with drawing_snapshot(drawing) as (snapshot, digest):
        return locate_redline_snapshot(pdf, snapshot, digest, page_number, slot, controls)


def locate_redline_snapshot(
    pdf: Path,
    snapshot: Path,
    digest: str,
    page_number: int,
    slot: int,
    controls: ControlPairs | ManualLocation | None = None,
) -> RedlineLocation | ManualLocation:
    """Use the same immutable DXF bytes for registration, target membership and preview."""
    with open_pdf_page(pdf, page_number) as (frame, page):
        if isinstance(controls, ManualLocation):
            if controls.frame != frame or controls.drawing_sha256 != digest:
                raise ValueError(
                    "Reopen the manual location with the same PDF, page and native DXF."
                )
            controls = [(point.page_xy, point.model_xy) for point in controls.controls]
        markup = next((m for m in page_markups(frame, page).markups if m.slot == slot), None)
        if markup is None:
            raise ValueError(f"Page {page_number} has no review markup at slot {slot}.")
        plotted = _page_labels(page, frame) if controls is None else {}
    doc = ezdxf.readfile(snapshot)
    unit = drawing_unit_from_document(doc).name.lower()
    report: RedlineLocation | ManualLocation
    if controls is None:
        report = RedlineLocation(frame=frame, markup=markup, drawing_sha256=digest, model_unit=unit)
        _match_labels(doc, plotted, report)
    else:
        report = ManualLocation(
            frame=frame,
            markup=markup,
            drawing_sha256=digest,
            model_unit=unit,
            controls=[ReviewerPoint(page_xy=p, model_xy=m) for p, m in controls],
        )
    _fit(report)
    if report.model_corners:
        report.targets, report.unreadable_target_handles = footprint_targets(
            doc, report.model_corners
        )
    return report


def _match_labels(doc, plotted, report: RedlineLocation) -> None:
    native = defaultdict(list)
    for entity in doc.modelspace().query("TEXT"):
        label = entity.dxf.text.rstrip()
        if label not in plotted:
            continue
        layer = doc.layers.get(entity.dxf.layer) if entity.dxf.layer in doc.layers else None
        if entity.dxf.invisible or (layer and (layer.is_off() or layer.is_frozen())):
            continue
        pt = entity.dxf.insert
        valid = (
            entity.dxf.halign == 0
            and entity.dxf.valign == 0
            and pt.z == 0
            and entity.dxf.extrusion == (0, 0, 1)
            and np.isfinite([pt.x, pt.y]).all()
        )
        native[label].append((entity.dxf.handle, (pt.x, pt.y)) if valid else None)
    for label in sorted(native):
        if len(plotted[label]) != 1 or len(native[label]) != 1:
            report.duplicate_labels.append(label)
        elif (candidate := native[label][0]) is not None:
            handle, point = candidate
            report.controls.append(
                ControlLabel(label=label, handle=handle, page_xy=plotted[label][0], model_xy=point)
            )
