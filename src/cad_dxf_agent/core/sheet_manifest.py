"""Inventory the layouts or pages of one immutable drawing snapshot."""

from __future__ import annotations

import hashlib
import mmap
import os
from collections import Counter
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, TextIO
from uuid import UUID

import ezdxf
from ezdxf import bbox, units
from ezdxf.entities import Insert
from pydantic import BaseModel, Field

from ..models.pdf_page import ReviewedLabel
from .image_setup import image_setup

Bounds = tuple[float, float, float, float]


class Sheet(BaseModel):
    sheet_number: str | None = None
    sheet_title: str | None = None
    revision: str | None = None
    bounds: Bounds | None = None
    review: list[str] = Field(default_factory=list)


class LayoutSheet(Sheet):
    kind: Literal["model", "paper"]
    layout_name: str
    block_record_handle: str
    entity_handles: list[str]
    coordinate_frame: Literal["layout WCS"] = "layout WCS"
    model_units: str | None = None
    plot_paper_units: str | None = None
    sheet_number_candidates: list[str]
    sheet_title_candidates: list[str] = Field(default_factory=list)
    revision_candidates: list[str]


class PageSheet(Sheet):
    kind: Literal["pdf"] = "pdf"
    page_number: int
    reviewed_labels: list[ReviewedLabel] = Field(default_factory=list)
    page_label: str | None
    visual_sha256: str
    content_sha256: str | None = None
    to_display: tuple[int, int, int, int, float, float]
    media_box: Bounds
    crop_box: Bounds
    rotation_clockwise: int
    user_unit: float = Field(gt=0, allow_inf_nan=False)
    coordinate_frame: Literal["PDF default user space"] = "PDF default user space"


class DrawingManifest(BaseModel):
    schema_version: Literal[1] = 1
    filename: str
    source_sha256: str
    source_format: Literal["dxf", "pdf"]
    supplied_revision: str | None
    drawing_fingerprint: str | None = None
    sheets: list[LayoutSheet | PageSheet]


class ManifestError(ValueError):
    """The input could not be inventoried reliably."""


class LabelEvidenceError(ManifestError):
    """A reviewed label does not belong to this sheet."""


class ManifestSourceChangedError(ManifestError):
    """The snapshot is not the source recorded in the supplied manifest."""


def _drawing_fingerprint(doc: ezdxf.document.Drawing, path: Path) -> str | None:
    raw = doc.header.get("$FINGERPRINTGUID", "")
    if not isinstance(raw, str) or not raw.isascii():
        return None
    try:
        guid = UUID(raw)
    except ValueError:
        return None
    if not guid.int:
        return None
    # ezdxf creates a random GUID on read for absent and zero-valued headers.
    # Only retain a parsed GUID if its original spelling occurs in the snapshot.
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        return str(guid) if data.find(raw.encode("ascii")) >= 0 else None


def _layout_sheets(doc: ezdxf.document.Drawing, revision: str | None) -> list[LayoutSheet]:
    sheets = []
    for layout in doc.layouts:
        numbers: set[str] = set()
        titles: set[str] = set()
        revisions: set[str] = set()
        handles = []
        for entity in layout:
            handles.append(entity.dxf.handle)
            if isinstance(entity, Insert):
                for attr in entity.attribs:
                    tag = attr.dxf.tag.strip().upper()
                    value = attr.dxf.text.strip()
                    if value and tag in {"SHEET_NO", "SHEET_NUMBER"}:
                        numbers.add(value)
                    if value and tag == "SHEET_TITLE":
                        titles.add(value)
                    if value and tag in {"REV", "REV_NO", "REVISION"}:
                        revisions.add(value)
        ext = bbox.extents(layout)
        bounds = None
        if ext.has_data:
            bounds = (ext.extmin.x, ext.extmin.y, ext.extmax.x, ext.extmax.y)
        model = layout.is_modelspace
        unit_code = doc.header.get("$INSUNITS", 0)
        model_unit = units.unit_name(unit_code) if model and 1 <= unit_code <= 24 else None
        paper_unit = None
        if not model:
            plot_code = layout.dxf_layout.dxf.get("plot_paper_units")
            paper_unit = {0: "inches", 1: "millimeters", 2: "pixels"}.get(plot_code)
        review = []
        if len(numbers) != 1:
            review.append("conflicting_sheet_numbers" if numbers else "missing_sheet_number")
        if len(titles) > 1:
            review.append("conflicting_sheet_titles")
        candidates = revisions | ({revision} if revision else set())
        if len(candidates) != 1:
            review.append("conflicting_revisions" if candidates else "missing_revision")
        if model and not model_unit:
            review.append("unknown_model_units")
        sheets.append(
            LayoutSheet(
                kind="model" if model else "paper",
                layout_name=layout.name,
                block_record_handle=layout.layout_key,
                entity_handles=handles,
                model_units=model_unit,
                plot_paper_units=paper_unit,
                bounds=bounds,
                sheet_number=next(iter(numbers)) if len(numbers) == 1 else None,
                revision=next(iter(candidates)) if len(candidates) == 1 else None,
                sheet_number_candidates=sorted(numbers),
                sheet_title=next(iter(titles)) if len(titles) == 1 else None,
                sheet_title_candidates=sorted(titles),
                revision_candidates=sorted(revisions),
                review=review,
            )
        )
    counts = Counter(sheet.sheet_number for sheet in sheets if sheet.sheet_number)
    for sheet in sheets:
        if sheet.sheet_number and counts[sheet.sheet_number] > 1:
            sheet.review.append("duplicate_sheet_number")
    return sheets


def _image_hash(image) -> str:
    digest = hashlib.sha256(f"rgb:{image.width}x{image.height}:".encode())
    digest.update(image.tobytes())
    return digest.hexdigest()


def _content_hash(image) -> str | None:
    """Ignore white page margins; a uniform page carries no distinguishing marks."""
    from PIL import Image, ImageChops

    if all(low == high for low, high in image.getextrema()):
        return None
    bounds = ImageChops.difference(image, Image.new("RGB", image.size, "white")).getbbox()
    return _image_hash(image.crop(bounds)) if bounds else None


def pdf_display_transform(bounds: Bounds, rotation: int) -> tuple[int, int, int, int, float, float]:
    """Map PDF default user space into the displayed crop with a top-left origin."""
    x0, y0, x1, y1 = bounds
    transforms = {
        0: (1, 0, 0, -1, -x0, y1),
        90: (0, 1, 1, 0, -y0, -x0),
        180: (-1, 0, 0, 1, x1, -y0),
        270: (0, -1, -1, 0, y1, x1),
    }
    return transforms[rotation]


def _pdf_sheets(path: Path, revision: str | None, labels: list[ReviewedLabel]) -> list[PageSheet]:
    try:
        import pdfplumber
        import pypdfium2 as pdfium
        from pdfminer.pdftypes import resolve1
    except ImportError as exc:
        raise ManifestError("PDF libraries missing. " + image_setup("convert")) from exc

    pages = []
    with pdfplumber.open(path) as pdf, closing(pdfium.PdfDocument(path)) as rendered:
        rendered.init_forms()
        if len(pdf.pages) != len(rendered):
            raise ManifestError("PDF readers disagree on page count")
        by_page: dict[int, list[ReviewedLabel]] = {}
        for label in labels:
            if label.frame.page > len(rendered):
                raise LabelEvidenceError("reviewed label refers to a missing PDF page")
            entries = by_page.setdefault(label.frame.page, [])
            if label not in entries:
                entries.append(label)
        for index, page in enumerate(pdf.pages, start=1):
            raw = page.page_obj
            with closing(rendered[index - 1]) as visible:
                size = visible.get_size()
                reviewed = sorted(by_page.get(index, []), key=lambda v: (v.field, v.region, v.text))
                if any((v.frame.width, v.frame.height) != size for v in reviewed):
                    raise LabelEvidenceError(
                        "label frame dimensions disagree with the displayed PDF page"
                    )
                longest = max(size)
                if longest <= 0:
                    raise ManifestError(f"invalid visible dimensions on page {index}")
                scale = min(1.0, 1024 / longest)
                with closing(visible.render(scale=scale)) as bitmap:
                    image = bitmap.to_pil().convert("RGB")
                    visual_hash = _image_hash(image)
                if raw.rotate:
                    # Render in the original orientation so glyph rasterization is comparable.
                    with closing(
                        visible.render(scale=scale, rotation=(-raw.rotate) % 360)
                    ) as bitmap:
                        image = bitmap.to_pil().convert("RGB")
                content_hash = _content_hash(image)
            numbers = {v.text for v in reviewed if v.field == "sheet_number"}
            titles = {v.text for v in reviewed if v.field == "sheet_title"}
            review = ["uncalibrated_drawing_scale"]
            if len(numbers) != 1:
                review.append("conflicting_sheet_numbers" if numbers else "missing_sheet_number")
            if len(titles) > 1:
                review.append("conflicting_sheet_titles")
            if revision is None:
                review.append("missing_revision")
            mx0, my0, mx1, my1 = raw.mediabox
            cx0, cy0, cx1, cy1 = raw.cropbox
            x0, y0 = max(mx0, cx0), max(my0, cy0)
            x1, y1 = min(mx1, cx1), min(my1, cy1)
            if x1 <= x0 or y1 <= y0 or raw.rotate not in (0, 90, 180, 270):
                raise ManifestError(f"invalid visible box or rotation on page {index}")
            pages.append(
                PageSheet(
                    page_number=index,
                    reviewed_labels=reviewed,
                    sheet_number=next(iter(numbers)) if len(numbers) == 1 else None,
                    sheet_title=next(iter(titles)) if len(titles) == 1 else None,
                    page_label=raw.label,
                    visual_sha256=visual_hash,
                    content_sha256=content_hash,
                    media_box=(mx0, my0, mx1, my1),
                    crop_box=(cx0, cy0, cx1, cy1),
                    bounds=(x0, y0, x1, y1),
                    to_display=pdf_display_transform((x0, y0, x1, y1), raw.rotate),
                    rotation_clockwise=raw.rotate,
                    user_unit=float(resolve1(raw.attrs.get("UserUnit", 1))),
                    revision=revision,
                    review=review,
                )
            )
    if not pages:
        raise ManifestError("the PDF contains no pages")
    counts = Counter(p.visual_sha256 for p in pages)
    sheet_counts = Counter(p.sheet_number for p in pages if p.sheet_number)
    for entry in pages:
        if entry.sheet_number and sheet_counts[entry.sheet_number] > 1:
            entry.review.append("duplicate_sheet_number")
        if counts[entry.visual_sha256] > 1:
            entry.review.append("duplicate_page_appearance")
    return pages


@contextmanager
def drawing_snapshot(source: Path) -> Iterator[tuple[Path, str]]:
    """Yield a private copy and the digest of the bytes in that copy."""
    digest = hashlib.sha256()
    with TemporaryDirectory() as directory:
        snapshot = Path(directory) / ("drawing" + source.suffix.lower())
        with source.open("rb") as reader, snapshot.open("wb") as writer:
            while chunk := reader.read(1024 * 1024):
                digest.update(chunk)
                writer.write(chunk)
        yield snapshot, digest.hexdigest()


def build_manifest(
    source: Path,
    revision: str | None = None,
    *,
    label_files: tuple[Path, ...] = (),
    reviewed_labels: tuple[ReviewedLabel, ...] = (),
    expected_sha256: str | None = None,
) -> DrawingManifest:
    suffix = source.suffix.lower()
    if suffix not in {".dxf", ".pdf"}:
        raise ManifestError("expected a DXF or PDF file")
    revision = revision.strip() if revision else None
    with drawing_snapshot(source) as (snapshot, source_hash):
        if expected_sha256 is not None and source_hash != expected_sha256:
            raise ManifestSourceChangedError("Source drawing hash differs from the recorded hash.")
        if (label_files or reviewed_labels) and suffix != ".pdf":
            raise ManifestError("reviewed page labels require a PDF")
        labels = [ReviewedLabel.model_validate_json(path.read_bytes()) for path in label_files]
        labels.extend(reviewed_labels)
        if any(label.frame.source_sha256 != source_hash for label in labels):
            raise LabelEvidenceError("reviewed label belongs to a different source revision")
        # Parsers raise different exceptions for malformed binaries and unavailable renderers.
        try:
            sheets: list[LayoutSheet | PageSheet] = []
            fingerprint = None
            if suffix == ".dxf":
                doc = ezdxf.readfile(snapshot)
                fingerprint = _drawing_fingerprint(doc, snapshot)
                sheets.extend(_layout_sheets(doc, revision or None))
            else:
                sheets.extend(_pdf_sheets(snapshot, revision or None, labels))
        except ManifestError:
            raise
        except Exception as exc:
            raise ManifestError(f"unable to read {source.name}: {exc}") from exc
    return DrawingManifest(
        filename=source.name,
        source_sha256=source_hash,
        source_format="dxf" if suffix == ".dxf" else "pdf",
        supplied_revision=revision or None,
        drawing_fingerprint=fingerprint,
        sheets=sheets,
    )


def save_manifest(manifest: DrawingManifest, output: Path) -> None:
    save_sidecar(manifest, output)


@contextmanager
def new_text_output(output: Path) -> Iterator[TextIO]:
    """Publish a complete UTF-8 file, refusing to overwrite any existing path."""
    with TemporaryDirectory(dir=output.parent) as staging:
        staged = Path(staging) / "report"
        with staged.open("w", encoding="utf-8", newline="") as stream:
            yield stream
        os.link(staged, output)


def save_sidecar(report: BaseModel, output: Path) -> None:
    with new_text_output(output) as stream:
        stream.write(report.model_dump_json(indent=2) + "\n")
