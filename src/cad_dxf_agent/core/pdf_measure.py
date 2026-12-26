"""Reviewed, uniform scales scoped to rectangular viewports of an exact PDF page."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections.abc import Sequence
from contextlib import closing, contextmanager
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Annotated, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from shapely.geometry import LineString, Polygon, box

from ..models.cad_schema import DrawingUnit
from ..models.pdf_page import PageFrame, Point, PositiveLength, Rectangle, Segment
from .image_setup import image_setup
from .sheet_manifest import drawing_snapshot
from .units import conversion_factor

Unit = Literal["in", "ft", "yd", "mm", "cm", "m"]
UNITS = {
    "in": DrawingUnit.INCHES,
    "ft": DrawingUnit.FEET,
    "yd": DrawingUnit.YARDS,
    "mm": DrawingUnit.MILLIMETERS,
    "cm": DrawingUnit.CENTIMETERS,
    "m": DrawingUnit.METERS,
}


# A dash in a printed dimension separates feet from inches or whole from fractional inches.
_DECIMAL = r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)"
_FEET = re.compile(rf"({_DECIMAL})\s*'")
_DIMENSION = re.compile(
    r"(?:(?P<feet>[0-9]+)\s*'\s*(?:-\s*)?)?"
    rf"(?:(?P<decimal>{_DECIMAL})|"
    r"(?:(?P<whole>[0-9]+)(?:\s*-\s*|\s+))?(?P<fraction>[0-9]+/[0-9]+))"
    r'\s*(?P<inch_mark>")?'
)
_DIMENSION_MARKS = str.maketrans({"′": "'", "’": "'", "″": '"', "”": '"', "⁄": "/"})


# Integer micrometers keep a printed decimal or fraction exact through unit conversion.
_MICROMETERS = {
    "mm": 1000,
    "cm": 10_000,
    "m": 1_000_000,
    "in": 25_400,
    "ft": 304_800,
    "yd": 914_400,
}
_UNIT_SUFFIX = re.compile(r"(?:mm|cm|m|in|ft|yd)\Z")
_GROUPED_DECIMAL = re.compile(r"[0-9]{1,3}(?:[ \u00a0\u2009\u202f][0-9]{3})+(?:\.[0-9]+)?")


def _printed_distance(text: str, unit: Unit) -> float:
    dimension = text.strip().translate(_DIMENSION_MARKS)
    suffix = _UNIT_SUFFIX.search(dimension)
    if suffix:
        dimension = dimension[: suffix.start()].rstrip()
        if _GROUPED_DECIMAL.fullmatch(dimension):
            dimension = "".join(dimension.split())

    # Expand only a terminal fraction so 6½ becomes 6 1/2, never 61/2.
    dimension = re.sub(
        r'([¼½¾⅐-⅞])(?=\s*"?$)',
        lambda match: " " + unicodedata.normalize("NFKC", match[1]).replace("⁄", "/"),
        dimension,
    ).strip()
    feet = _FEET.fullmatch(dimension)
    if feet and not suffix:
        return float(12 * Fraction(feet[1])) * conversion_factor(DrawingUnit.INCHES, UNITS[unit])

    parts = _DIMENSION.fullmatch(dimension)
    if not parts or (parts["feet"] and not parts["inch_mark"]):
        raise ValueError("Invalid dimension")
    amount = Fraction(parts["decimal"] or parts["fraction"]) + int(parts["whole"] or 0)
    if suffix:
        if parts["inch_mark"]:
            raise ValueError("Conflicting dimension units")
        return float(amount * _MICROMETERS[suffix[0]] / _MICROMETERS[unit])
    if parts["inch_mark"]:
        inches = amount + 12 * int(parts["feet"] or 0)
        return float(inches) * conversion_factor(DrawingUnit.INCHES, UNITS[unit])
    return float(amount)


def parse_reference_distance(text: str, unit: Unit) -> float:
    """Read a selected-unit quantity or convert a dimension with explicit drawing units."""
    try:
        distance = float(text)
    except ValueError:
        try:
            distance = _printed_distance(text, unit)
        except (ValueError, ZeroDivisionError, OverflowError) as exc:
            raise ValueError(
                "Enter a positive distance in the selected unit or a labelled dimension "
                "such as 2 400 mm or 12′-6 1/2″."
            ) from exc
    if not math.isfinite(distance) or distance <= 0:
        raise ValueError("Reference distance must be positive and finite.")
    return distance


class ViewportCalibration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    frame: PageFrame
    viewport: Rectangle
    reference: Segment
    distance: PositiveLength
    unit: Unit

    @model_validator(mode="before")
    @classmethod
    def read_dimension(cls, data: object) -> object:
        if isinstance(data, dict) and isinstance(data.get("distance"), str):
            unit = data.get("unit")
            if isinstance(unit, str) and unit in UNITS:
                return {
                    **data,
                    "distance": parse_reference_distance(data["distance"], cast(Unit, unit)),
                }
        return data

    @model_validator(mode="after")
    def validate_geometry(self):
        left, top, right, bottom = self.viewport
        if not (0 <= left < right <= self.frame.width and 0 <= top < bottom <= self.frame.height):
            raise ValueError("viewport must be a positive rectangle inside the displayed crop")
        if any(not (left <= x <= right and top <= y <= bottom) for x, y in self.reference):
            raise ValueError("both reference points must lie inside the viewport")
        if self.reference[0] == self.reference[1]:
            raise ValueError("reference endpoints must be distinct")
        return self

    def scale(self, unit: Unit) -> float:
        paper_distance = math.dist(*self.reference)
        factor = self.distance / paper_distance * conversion_factor(UNITS[self.unit], UNITS[unit])
        if not math.isfinite(factor) or factor <= 0:
            raise ValueError("reference scale is outside the supported numerical range")
        return factor


def read_evidence_json(path: Path):
    return parse_evidence_json(path.read_bytes(), path.name)


def parse_evidence_json(data: str | bytes, name: str, *, parse_float=float):
    def unique_fields(pairs):
        fields = {}
        for key, value in pairs:
            if key in fields:
                raise ValueError(f"duplicate field {key!r} in {name}")
            fields[key] = value
        return fields

    return json.loads(data, object_pairs_hook=unique_fields, parse_float=parse_float)


class CalibrationSet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1]
    viewports: Annotated[list[ViewportCalibration], Field(min_length=1)]

    @classmethod
    def read(cls, path: Path | bytes, frame: PageFrame) -> CalibrationSet:
        """Read a local evidence file or a snapshot retained for replay."""
        if isinstance(path, bytes):
            return cls.from_json(path, frame)
        return cls.from_json(path.read_bytes(), frame, name=path.name)

    @classmethod
    def from_json(
        cls, data: bytes, frame: PageFrame, *, name: str = "calibration"
    ) -> CalibrationSet:
        """Decode supplied evidence without resolving a filename."""
        result = cls.model_validate(parse_evidence_json(data, name))
        if any(v.frame.source_sha256 != frame.source_sha256 for v in result.viewports):
            raise ValueError("calibration belongs to a different source revision")
        return result


class LengthMeasurement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    frame: PageFrame
    line: Segment
    physical_length: PositiveLength
    unit: Unit
    calibrations: list[ViewportCalibration]


class PathMeasurement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    frame: PageFrame
    vertices: list[Point]
    segment_lengths: list[PositiveLength]
    physical_length: PositiveLength
    unit: Unit
    calibrations: list[ViewportCalibration]


class TracedArea(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vertices: list[Point]
    physical_area: Annotated[float, Field(gt=0, allow_inf_nan=False)]


class AreaMeasurement(TracedArea):
    frame: PageFrame
    gross_area: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    deducted_area: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    openings: list[TracedArea]
    unit: str
    calibrations: list[ViewportCalibration]

    @model_validator(mode="before")
    @classmethod
    def read_perimeter_only_report(cls, data: object) -> object:
        if isinstance(data, dict) and {"gross_area", "deducted_area", "openings"}.isdisjoint(data):
            # Earlier reports measured one exterior and had no deductions.
            return {
                **data,
                "gross_area": data.get("physical_area"),
                "deducted_area": 0,
                "openings": [],
            }
        return data


Measurement = LengthMeasurement | PathMeasurement | AreaMeasurement


@contextmanager
def open_pdf_page(source: Path, number: int):
    """Read only the requested page from a snapshot; keep its renderer alive for picking."""
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise ValueError(
            "PDF measurement requires the convert extra. " + image_setup("convert")
        ) from exc
    if number < 1:
        raise ValueError("page numbers start at 1")
    if source.suffix.lower() != ".pdf":
        raise ValueError("expected a PDF source")
    with drawing_snapshot(source) as (snapshot, digest):
        try:
            with closing(pdfium.PdfDocument(snapshot)) as doc:
                if number > len(doc):
                    raise ValueError(f"page {number} exceeds the document length of {len(doc)}")
                doc.init_forms()
                with closing(doc[number - 1]) as page:
                    width, height = page.get_size()
                    frame = PageFrame(source_sha256=digest, page=number, width=width, height=height)
                    yield frame, page
        except pdfium.PdfiumError as exc:
            raise ValueError(f"unable to read PDF page {number}: {exc}") from exc


def measure_length(
    frame: PageFrame, line: Segment, records: list[ViewportCalibration], unit: Unit
) -> LengthMeasurement:
    for x, y in line:
        if not (0 <= x <= frame.width and 0 <= y <= frame.height):
            raise ValueError("measurement endpoints must lie inside the displayed crop")
    if line[0] == line[1]:
        raise ValueError("measurement endpoints must be distinct")
    geometry = LineString(line)
    scale, intersecting = _measurement_scale(frame, geometry, records, unit)
    return LengthMeasurement(
        frame=frame,
        line=line,
        physical_length=math.dist(*line) * scale,
        unit=unit,
        calibrations=intersecting,
    )


def measure_path(
    frame: PageFrame, vertices: list[Point], records: list[ViewportCalibration], unit: Unit
) -> PathMeasurement:
    if len(vertices) < 2:
        raise ValueError("trace a start and at least one more point")
    if any(not (0 <= x <= frame.width and 0 <= y <= frame.height) for x, y in vertices):
        raise ValueError("all path vertices must lie inside the displayed crop")
    if any(a == b for a, b in pairwise(vertices)):
        raise ValueError("consecutive path vertices must be distinct")
    scale, calibrations = _measurement_scale(frame, LineString(vertices), records, unit)
    lengths = [math.dist(a, b) * scale for a, b in pairwise(vertices)]
    try:
        total = math.fsum(lengths)
    except OverflowError as exc:
        raise ValueError("path length exceeds the supported numerical range") from exc
    return PathMeasurement(
        frame=frame,
        vertices=vertices,
        segment_lengths=lengths,
        physical_length=total,
        unit=unit,
        calibrations=calibrations,
    )


def _trace_polygon(frame: PageFrame, vertices: list[Point]) -> tuple[list[Point], Polygon]:
    if len(vertices) > 1 and vertices[0] == vertices[-1]:
        vertices = vertices[:-1]
    if len(vertices) < 3 or len(set(vertices)) != len(vertices):
        raise ValueError("trace at least three distinct vertices without repeating a corner")
    if any(not (0 <= x <= frame.width and 0 <= y <= frame.height) for x, y in vertices):
        raise ValueError("all polygon vertices must lie inside the displayed crop")
    polygon = Polygon(vertices)
    if not polygon.is_valid or polygon.area <= 0:
        raise ValueError("trace one non-self-intersecting outline with positive area")
    return vertices, polygon


def measure_area(
    frame: PageFrame,
    vertices: list[Point],
    records: list[ViewportCalibration],
    unit: Unit,
    *,
    openings: Sequence[list[Point]] = (),
) -> AreaMeasurement:
    vertices, polygon = _trace_polygon(frame, vertices)
    # Gross and deducted quantities both depend on the scale across the full footprint.
    scale, calibrations = _measurement_scale(frame, polygon, records, unit)
    holes: list[Polygon] = []
    deductions: list[TracedArea] = []
    for number, ring in enumerate(openings, start=1):
        try:
            corners, hole = _trace_polygon(frame, ring)
        except ValueError as exc:
            raise ValueError(f"opening {number}: {exc}") from exc
        if not polygon.contains_properly(hole):
            raise ValueError(f"opening {number} must lie strictly inside the exterior boundary")
        for previous, other in enumerate(holes, start=1):
            if hole.intersects(other):
                raise ValueError(f"openings {previous} and {number} overlap or touch")
        holes.append(hole)
        deductions.append(TracedArea(vertices=corners, physical_area=hole.area * scale * scale))
    net = math.fsum([polygon.area, *(-hole.area for hole in holes)])
    return AreaMeasurement(
        frame=frame,
        vertices=vertices,
        physical_area=net * scale * scale,
        gross_area=polygon.area * scale * scale,
        deducted_area=math.fsum(item.physical_area for item in deductions),
        openings=deductions,
        unit=f"{unit}2",
        calibrations=calibrations,
    )


def _measurement_scale(
    frame: PageFrame,
    geometry: LineString | Polygon,
    records: list[ViewportCalibration],
    unit: Unit,
) -> tuple[float, list[ViewportCalibration]]:
    intersecting = []
    covered = False
    for record in records:
        if record.frame.source_sha256 != frame.source_sha256:
            raise ValueError("calibration belongs to a different source revision")
        if record.frame.page != frame.page:
            continue
        if record.frame != frame:
            raise ValueError("calibration page dimensions disagree with the displayed crop")
        region = box(*record.viewport)
        if region.intersects(geometry):
            intersecting.append(record)
            covered |= region.covers(geometry)
    if not covered:
        raise ValueError("no confirmed viewport covers the whole measurement")
    scale = intersecting[0].scale(unit)
    if any(not math.isclose(record.scale(unit), scale, rel_tol=1e-9) for record in intersecting):
        raise ValueError("measurement intersects viewports with conflicting scales")
    return scale, intersecting


def parse_measurement(data: str | bytes, name: str) -> Measurement:
    return TypeAdapter(Measurement).validate_python(parse_evidence_json(data, name))


def read_measurement(path: Path) -> Measurement:
    return parse_measurement(path.read_bytes(), path.name)


def measurement_unit(report: Measurement) -> Unit:
    if isinstance(report, AreaMeasurement):
        unit = report.unit.removesuffix("2")
        if unit not in UNITS or report.unit != f"{unit}2":
            raise ValueError(f"unknown area unit {report.unit!r}")
        return cast(Unit, unit)
    return report.unit


def replay_trace(saved: Measurement, records: list[ViewportCalibration], unit: Unit) -> Measurement:
    if isinstance(saved, LengthMeasurement):
        return measure_length(saved.frame, saved.line, records, unit)
    if isinstance(saved, PathMeasurement):
        return measure_path(saved.frame, saved.vertices, records, unit)
    return measure_area(
        saved.frame,
        saved.vertices,
        records,
        unit,
        openings=[opening.vertices for opening in saved.openings],
    )


def verify_saved_trace(saved: Measurement, records: list[ViewportCalibration]) -> Measurement:
    actual = replay_trace(saved, records, measurement_unit(saved))
    for field, value in actual:
        if value != getattr(saved, field):
            raise ValueError(f"saved {field} differs from the recalculated evidence")
    return actual


@contextmanager
def verified_measurement(saved: Measurement, source: Path, calibration: Path | bytes):
    """Recalculate the complete saved trace on a snapshot of its original drawing."""
    with open_pdf_page(source, saved.frame.page) as (frame, page):
        if frame != saved.frame:
            raise ValueError("source revision or displayed page dimensions differ from the report")
        records = CalibrationSet.read(calibration, frame).viewports
        yield verify_saved_trace(saved, records), page
