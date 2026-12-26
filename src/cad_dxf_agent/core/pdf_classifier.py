"""Classify PDF content from page-space evidence and report what reached the DXF."""

from __future__ import annotations

import math
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from shapely.geometry import box
from shapely.ops import unary_union

PDF_IMPORT_SCOPE_KEY = "CAD_PDF_IMPORT_SCOPE"


def pdf_takeoff_review(metadata: dict) -> str | None:
    scope = metadata.get("pdf_import_scope")
    if not scope:
        return None
    return (
        f"PDF extraction scope is {scope}. Whole-drawing takeoff is unavailable. "
        "Inspect the source PDF or measure a reviewer-calibrated viewport."
    )


class PageContentType(StrEnum):
    """Content type classification for a single PDF page."""

    EMPTY = "empty"
    VECTOR_LAYOUT = "vector_layout"
    RASTER_SCANNED = "raster_scanned"
    MIXED = "mixed"
    COVER_TEXT_HEAVY = "cover_text_heavy"


@dataclass
class PageClassification:
    """Classification result for one PDF page."""

    page_num: int
    content_type: PageContentType
    vector_count: int
    image_count: int
    image_area_ratio: float
    text_count: int

    dropped_curves: int | None = None
    imported_geometry: int | None = None
    backend: str = "pymupdf"

    @property
    def confidence(self) -> str:
        """Strength of the heuristic content label, independent of extraction fidelity."""
        if self.image_count and self.vector_count:
            return "limited"
        if self.vector_count and self.text_count and self.vector_count <= 50:
            return "limited"
        return "high" if not self.image_count or self.image_area_ratio >= 0.5 else "limited"

    def report(self) -> dict:
        losses = []
        if self.image_count:
            losses.append("Embedded images are absent from the working DXF.")
        if self.dropped_curves:
            losses.append(f"{self.dropped_curves} curve paths omitted.")
        if self.imported_geometry == 0:
            losses.append("No measurable vector geometry was imported.")
        elif self.backend == "pdfplumber" and self.imported_geometry is not None:
            filtered = self.vector_count - (self.dropped_curves or 0) - self.imported_geometry
            if filtered > 0:
                losses.append(f"{filtered} lines or rectangles omitted by the size filter.")
        return {
            "page": self.page_num + 1,
            "type": self.content_type.value,
            "confidence": self.confidence,
            "backend": self.backend,
            "vectors": self.vector_count,
            "text": self.text_count,
            "images": self.image_count,
            "image_area_ratio": self.image_area_ratio,
            "imported_geometry": self.imported_geometry,
            "dropped_curves": self.dropped_curves,
            "review": losses,
        }


def _coverage(page_box, placements: Iterable) -> float:
    """Fraction covered by the union of clipped image placement rectangles."""
    x0, y0, x1, y1 = page_box
    area = (x1 - x0) * (y1 - y0)
    if x1 <= x0 or y1 <= y0 or not math.isfinite(area):
        return 0.0
    clipped = []
    for left, top, right, bottom in placements:
        left, right = max(x0, left), min(x1, right)
        top, bottom = max(y0, top), min(y1, bottom)
        if left < right and top < bottom:
            clipped.append(box(left, top, right, bottom))
    return min(1.0, unary_union(clipped).area / area) if clipped else 0.0


def classify_plumber_page(page, page_num: int, word_count: int) -> PageClassification:
    curves = len(page.curves)
    vectors = len(page.lines) + len(page.rects) + curves
    images = page.images
    coverage = _coverage(page.bbox, ((i["x0"], i["top"], i["x1"], i["bottom"]) for i in images))
    return PageClassification(
        page_num,
        _classify_page(vectors, len(images), coverage, word_count),
        vectors,
        len(images),
        coverage,
        word_count,
        dropped_curves=curves,
        backend="pdfplumber",
    )


def classify_pdf_pages(source_path: Path) -> list[PageClassification]:
    """Classify pages with the optional PyMuPDF backend used for conversion."""
    import fitz

    results = []
    with closing(fitz.open(str(source_path))) as doc:
        for number, page in enumerate(doc):
            vector_count = sum(len(path.get("items", [])) for path in page.get_drawings())
            images = page.get_image_info()
            # PyMuPDF reports placements in the unrotated, crop-local coordinate system.
            coverage = _coverage(
                (0, 0, page.cropbox.width, page.cropbox.height), (i["bbox"] for i in images)
            )
            blocks = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE).get("blocks", [])
            spans = sum(
                1
                for block in blocks
                if block.get("type") == 0
                for line in block.get("lines", [])
                for span in line.get("spans", [])
                if span.get("text", "").strip()
            )
            kind = _classify_page(vector_count, len(images), coverage, spans)
            results.append(
                PageClassification(number, kind, vector_count, len(images), coverage, spans)
            )
    return results


def _classify_page(
    vector_count: int,
    image_count: int,
    image_area_ratio: float,
    text_count: int,
) -> PageContentType:
    """Apply heuristic rules to classify a page."""
    has_vectors = vector_count > 50
    has_large_images = image_area_ratio > 0.5
    is_text_heavy = text_count > 20 and vector_count < 50

    if vector_count == image_count == text_count == 0:
        return PageContentType.EMPTY
    if has_large_images and not has_vectors:
        return PageContentType.RASTER_SCANNED
    if vector_count and not image_count and not text_count:
        return PageContentType.VECTOR_LAYOUT
    if image_count and vector_count and image_area_ratio <= 0.1 and not is_text_heavy:
        return PageContentType.VECTOR_LAYOUT
    if is_text_heavy:
        return PageContentType.COVER_TEXT_HEAVY
    if has_vectors and has_large_images:
        return PageContentType.MIXED
    if has_vectors:
        return PageContentType.VECTOR_LAYOUT
    if image_count > 0 and (has_large_images or vector_count < 10):
        return PageContentType.RASTER_SCANNED
    # Fallback: few vectors, few images, little text
    return PageContentType.COVER_TEXT_HEAVY
