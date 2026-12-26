"""Validate a calibration against an open source PDF before taking measurements."""

from contextlib import closing
from pathlib import Path

from ..models.pdf_page import PageFrame, Point, Segment
from .pdf_measure import (
    AreaMeasurement,
    CalibrationSet,
    LengthMeasurement,
    PathMeasurement,
    Unit,
    ViewportCalibration,
    measure_area,
    measure_length,
    measure_path,
)
from .review import MAX_EVIDENCE, ReviewError, check_files, operation

MAX_VERTICES = 100_000
MAX_OPENINGS = 1024


@operation
def document_calibration(path: Path, frame: PageFrame, page) -> CalibrationSet:
    """Read a local CLI file or an MCP worker's staged file."""
    check_files(path)
    return _validate_calibration(path.read_bytes(), frame, page)


@operation
def document_calibration_json(raw: str, frame: PageFrame, page) -> CalibrationSet:
    """Treat workstation input exclusively as JSON content."""
    return _validate_calibration(raw.encode("utf-8"), frame, page)


def _validate_calibration(data: bytes, frame: PageFrame, page) -> CalibrationSet:
    if len(data) > MAX_EVIDENCE:
        raise ReviewError("limit", "Calibration exceeds the evidence limit.")
    calibration = CalibrationSet.from_json(data, frame)
    dimensions = {frame.page: (frame.width, frame.height)}
    for record in calibration.viewports:
        number = record.frame.page
        if number > len(page.pdf):
            raise ValueError("A calibrated page does not exist in this source PDF.")
        if number not in dimensions:
            with closing(page.pdf[number - 1]) as other:
                dimensions[number] = other.get_size()
        if dimensions[number] != (record.frame.width, record.frame.height):
            raise ValueError("Calibration dimensions differ from the displayed crop.")
        record.scale(record.unit)
    return calibration


def _check_trace(vertices: list[Point], openings: list[list[Point]]) -> None:
    if len(openings) > MAX_OPENINGS or len(vertices) + sum(map(len, openings)) > MAX_VERTICES:
        raise ReviewError("limit", "PDF trace exceeds the vertex or opening limit.")


@operation
def length(
    frame: PageFrame, line: Segment, records: list[ViewportCalibration], unit: Unit
) -> LengthMeasurement:
    return measure_length(frame, line, records, unit)


@operation
def path_length(
    frame: PageFrame, vertices: list[Point], records: list[ViewportCalibration], unit: Unit
) -> PathMeasurement:
    _check_trace(vertices, [])
    return measure_path(frame, vertices, records, unit)


@operation
def area(
    frame: PageFrame,
    vertices: list[Point],
    records: list[ViewportCalibration],
    unit: Unit,
    *,
    openings: list[list[Point]],
) -> AreaMeasurement:
    _check_trace(vertices, openings)
    return measure_area(frame, vertices, records, unit, openings=openings)
