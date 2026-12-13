"""Original PDF page rendering and source-bound workstation measurements."""

from contextlib import closing
from pathlib import Path
from typing import BinaryIO

from pydantic import BaseModel, Field

from cad_dxf_agent.core.pdf_measure import (
    AreaMeasurement,
    CalibrationSet,
    Unit,
    measure_area,
    measure_length,
    open_pdf_page,
    parse_evidence_json,
)
from cad_dxf_agent.models.pdf_page import PageFrame, Point, Segment


class PdfCalibrationRequest(BaseModel):
    session_id: str
    frame: PageFrame
    calibration_json: str


class PdfLengthRequest(PdfCalibrationRequest):
    line: Segment
    unit: Unit


class PdfAreaRequest(PdfCalibrationRequest):
    vertices: list[Point]
    openings: list[list[Point]] = Field(default_factory=list)
    unit: Unit


def render_page(source: Path, number: int, output: Path | BinaryIO) -> tuple[PageFrame, int]:
    with open_pdf_page(source, number) as (frame, page):
        scale = min(150 / 72, 4096 / max(frame.width, frame.height))
        with closing(page.render(scale=scale)) as bitmap:
            bitmap.to_pil().save(output, format="PNG")
        return frame, len(page.pdf)


def review_calibration(source: Path, request: PdfCalibrationRequest) -> CalibrationSet:
    with open_pdf_page(source, request.frame.page) as (frame, page):
        if frame != request.frame:
            raise ValueError("The selected PDF revision or page dimensions have changed.")
        calibration = CalibrationSet.model_validate(
            parse_evidence_json(request.calibration_json, "calibration")
        )
        dimensions = {frame.page: (frame.width, frame.height)}
        for record in calibration.viewports:
            if record.frame.source_sha256 != frame.source_sha256:
                raise ValueError("Calibration belongs to a different source revision.")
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


def measure_source_length(source: Path, request: PdfLengthRequest):
    calibration = review_calibration(source, request)
    return measure_length(request.frame, request.line, calibration.viewports, request.unit)


def measure_source_area(source: Path, request: PdfAreaRequest) -> AreaMeasurement:
    calibration = review_calibration(source, request)
    return measure_area(
        request.frame,
        request.vertices,
        calibration.viewports,
        request.unit,
        openings=request.openings,
    )
