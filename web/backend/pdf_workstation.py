"""Original PDF page rendering and source-bound workstation measurements."""

import asyncio
from contextlib import closing, contextmanager
from pathlib import Path
from typing import BinaryIO

from pydantic import BaseModel, Field

from cad_dxf_agent.core.pdf_label import recognize_label, render_label_region
from cad_dxf_agent.core.pdf_measure import (
    AreaMeasurement,
    CalibrationSet,
    PathMeasurement,
    Unit,
    measure_area,
    measure_length,
    measure_path,
    open_pdf_page,
    parse_evidence_json,
    parse_measurement,
    verify_saved_trace,
)
from cad_dxf_agent.models.pdf_page import (
    LabelRegion,
    PageFrame,
    Point,
    ReviewedLabel,
    Segment,
    SuggestedLabel,
)


class PdfLabelRequest(LabelRegion):
    session_id: str
    confirmed_text: str | None = Field(default=None, max_length=512)


async def review_source_label(
    source: Path, request: PdfLabelRequest
) -> ReviewedLabel | SuggestedLabel:
    region = request.model_dump(include={"frame", "region", "field"})
    with open_pdf_page(source, request.frame.page) as (frame, page):
        if frame != request.frame:
            raise ValueError("The selected PDF revision or page dimensions have changed.")
        if request.confirmed_text is not None:
            return ReviewedLabel(
                **region, schema_version=1, status="reviewed", text=request.confirmed_text
            )
        image = render_label_region(page, request)
    # PDFium stays on the event loop. Only the external OCR process waits on a worker.
    text = await asyncio.to_thread(recognize_label, image)
    return SuggestedLabel(**region, status="suggested", text=text)


class PdfCalibrationRequest(BaseModel):
    session_id: str
    frame: PageFrame
    calibration_json: str


class PdfLengthRequest(PdfCalibrationRequest):
    line: Segment
    unit: Unit


class PdfTraceRequest(PdfCalibrationRequest):
    vertices: list[Point]
    unit: Unit


class PdfAreaRequest(PdfTraceRequest):
    openings: list[list[Point]] = Field(default_factory=list)


def render_page(source: Path, number: int, output: Path | BinaryIO) -> tuple[PageFrame, int]:
    with open_pdf_page(source, number) as (frame, page):
        scale = min(150 / 72, 4096 / max(frame.width, frame.height))
        with closing(page.render(scale=scale)) as bitmap:
            bitmap.to_pil().save(output, format="PNG")
        return frame, len(page.pdf)


def _document_calibration(raw: str, frame: PageFrame, page) -> CalibrationSet:
    calibration = CalibrationSet.model_validate(parse_evidence_json(raw, "calibration"))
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


def review_calibration(source: Path, request: PdfCalibrationRequest) -> CalibrationSet:
    with open_pdf_page(source, request.frame.page) as (frame, page):
        if frame != request.frame:
            raise ValueError("The selected PDF revision or page dimensions have changed.")
        return _document_calibration(request.calibration_json, frame, page)


class PdfReviewRequest(BaseModel):
    session_id: str
    measurement_json: str
    calibration_json: str


@contextmanager
def reviewed_source_measurement(source: Path, request: PdfReviewRequest):
    saved = parse_measurement(request.measurement_json, "measurement")
    with open_pdf_page(source, saved.frame.page) as (frame, page):
        if frame != saved.frame:
            raise ValueError(
                "The original PDF revision or page dimensions differ from the saved measurement."
            )
        calibration = _document_calibration(request.calibration_json, frame, page)
        yield verify_saved_trace(saved, calibration.viewports), page


def measure_source_length(source: Path, request: PdfLengthRequest):
    calibration = review_calibration(source, request)
    return measure_length(request.frame, request.line, calibration.viewports, request.unit)


def measure_source_path(source: Path, request: PdfTraceRequest) -> PathMeasurement:
    calibration = review_calibration(source, request)
    return measure_path(request.frame, request.vertices, calibration.viewports, request.unit)


def measure_source_area(source: Path, request: PdfAreaRequest) -> AreaMeasurement:
    calibration = review_calibration(source, request)
    return measure_area(
        request.frame,
        request.vertices,
        calibration.viewports,
        request.unit,
        openings=request.openings,
    )
