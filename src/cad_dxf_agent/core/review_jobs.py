"""Typed private messages for isolated drawing operations."""

from pathlib import Path
from typing import Literal

from pydantic import Field

from ..models.pdf_page import Point
from .review import Reason, ReviewRequest
from .review_drawings import SheetRequest
from .review_pdf_change import PdfChangeRequest
from .xref_delivery import DeliveryRequest
from .xref_geometry import GeometryRequest
from .xref_graph import XrefRequest

MAX_REGISTRATION_PAIRS = 4096


class RedlineRequest(ReviewRequest):
    kind: Literal["redline"] = "redline"
    pdf: Path
    drawing: Path
    page: int | None = None
    slot: int | None = None
    registration: Path | None = None
    controls: list[tuple[Point, Point]] | None = Field(
        default=None, max_length=MAX_REGISTRATION_PAIRS
    )
    locate: bool = False
    handle: str | None = None
    registered_handle: str | None = None
    approve: Path | None = None
    output: Path | None = None


MAX_JOB_BYTES = 1024 * 1024


class ReviewJob(ReviewRequest):
    request: (
        SheetRequest
        | PdfChangeRequest
        | RedlineRequest
        | XrefRequest
        | GeometryRequest
        | DeliveryRequest
    ) = Field(discriminator="kind")
    packet: Path | None = None
    with_manifest: bool = False


class Refusal(ReviewRequest):
    reason: Reason
    detail: str = Field(max_length=512, default="")
