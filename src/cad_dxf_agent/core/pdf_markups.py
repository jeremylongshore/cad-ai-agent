"""Read native PDF review comments and locate their rectangles on the original sheet."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from ..models.pdf_page import PageFrame, Rectangle
from .pdf_measure import open_pdf_page
from .sheet_manifest import pdf_display_transform


class PdfMarkup(BaseModel):
    slot: int
    subtype: str
    author: str
    contents: str
    region: Rectangle | None


class PageMarkups(BaseModel):
    schema_version: Literal[1] = 1
    frame: PageFrame
    markups: list[PdfMarkup]


def _string(api, annot, key: bytes) -> str:
    size = api.FPDFAnnot_GetStringValue(annot, key, None, 0)
    if size <= 2:
        return ""
    buffer = (api.FPDF_WCHAR * (size // 2))()
    api.FPDFAnnot_GetStringValue(annot, key, buffer, size)
    return bytes(buffer)[:-2].decode("utf-16-le", errors="replace")


def _region(api, annot, transform, frame: PageFrame) -> Rectangle | None:
    rect = api.FS_RECTF()
    if not api.FPDFAnnot_GetRect(annot, rect):
        return None
    a, b, c, d, e, f = transform
    # Quarter turns preserve axis alignment, so two opposite corners suffice.
    xs, ys = zip(
        *[
            (a * x + c * y + e, b * x + d * y + f)
            for x, y in ((rect.left, rect.bottom), (rect.right, rect.top))
        ],
        strict=True,
    )
    if not all(map(math.isfinite, (*xs, *ys))):
        return None
    left, top = max(0, min(xs)), max(0, min(ys))
    right, bottom = min(frame.width, max(xs)), min(frame.height, max(ys))
    return (left, top, right, bottom) if left < right and top < bottom else None


def read_page_markups(source: Path, number: int) -> PageMarkups:
    with open_pdf_page(source, number) as (frame, page):
        import pypdfium2.raw as api

        names = (
            "Text",
            "FreeText",
            "Line",
            "Square",
            "Circle",
            "Polygon",
            "PolyLine",
            "Highlight",
            "Underline",
            "Squiggly",
            "StrikeOut",
            "Stamp",
            "Caret",
            "Ink",
            "Redact",
        )
        subtypes = {getattr(api, "FPDF_ANNOT_" + name.upper()): name for name in names}
        transform = pdf_display_transform(page.get_bbox(), page.get_rotation())
        markups = []
        for index in range(api.FPDFPage_GetAnnotCount(page)):
            annot = api.FPDFPage_GetAnnot(page, index)
            if not annot:
                continue
            try:
                subtype = subtypes.get(api.FPDFAnnot_GetSubtype(annot))
                flags = api.FPDFAnnot_GetFlags(annot)
                if subtype and not flags & (
                    api.FPDF_ANNOT_FLAG_HIDDEN | api.FPDF_ANNOT_FLAG_NOVIEW
                ):
                    markups.append(
                        PdfMarkup(
                            slot=index + 1,
                            subtype=subtype,
                            author=_string(api, annot, b"T"),
                            contents=_string(api, annot, b"Contents"),
                            region=_region(api, annot, transform, frame),
                        )
                    )
            finally:
                api.FPDFPage_CloseAnnot(annot)
        return PageMarkups(frame=frame, markups=markups)
