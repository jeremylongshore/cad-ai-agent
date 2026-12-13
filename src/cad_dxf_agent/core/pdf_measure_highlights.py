"""Render verified measurement geometry in the displayed PDF coordinate frame."""

from __future__ import annotations

import math
import os
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from ..models.pdf_page import PageFrame, Point, Rectangle
from .pdf_measure import AreaMeasurement, LengthMeasurement, PathMeasurement

Measurement = LengthMeasurement | PathMeasurement | AreaMeasurement


def quantity_label(report: Measurement) -> str:
    if isinstance(report, AreaMeasurement):
        return (
            f"{report.physical_area:.8g} {report.unit} net "
            f"({report.gross_area:.8g} gross, {report.deducted_area:.8g} deducted)"
        )
    value = f"{report.physical_length:.8g} {report.unit}"
    if isinstance(report, PathMeasurement):
        return f"{value} across {len(report.segment_lengths)} segments"
    return value


def _detail_bounds(points: list[Point], frame: PageFrame) -> Rectangle:
    xs, ys = zip(*points, strict=True)
    pad = max(2.0, 0.12 * max(max(xs) - min(xs), max(ys) - min(ys)))
    return (
        max(0, min(xs) - pad),
        max(0, min(ys) - pad),
        min(frame.width, max(xs) + pad),
        min(frame.height, max(ys) + pad),
    )


def _draw_page(pdf, page, report, trace, bounds, source_name, title):
    from matplotlib.figure import Figure

    frame = report.frame
    lft, top, right, bottom = bounds
    scale = min(8, 2000 / max(right - lft, bottom - top))
    crop = (lft, frame.height - bottom, frame.width - right, top)
    with closing(page.render(scale=scale, crop=crop, draw_annots=True)) as bitmap:
        image = bitmap.to_pil().convert("RGB")
    # PDFium rounds the virtual page and each crop margin up to whole pixels.
    dx = frame.width / math.ceil(frame.width * scale)
    dy = frame.height / math.ceil(frame.height * scale)
    x = math.ceil(lft * scale) * dx
    y = math.ceil(top * scale) * dy
    fig = Figure(figsize=(11, 8.5))
    fig.text(0.05, 0.95, title, size=18, weight="bold")
    fig.text(0.05, 0.902, quantity_label(report), size=13)
    ax = fig.add_axes((0.05, 0.13, 0.9, 0.73))
    ax.imshow(image, origin="upper", extent=(x, x + image.width * dx, y + image.height * dy, y))
    for record in report.calibrations:
        ax.plot(*zip(*record.reference, strict=True), "o--", color="#1474aa", lw=1, ms=3)
    ax.plot(*zip(*trace, strict=True), "o-", color="#c12e48", lw=1.4, ms=3)
    if isinstance(report, AreaMeasurement):
        for opening in report.openings:
            ax.plot(
                *zip(*opening.vertices, opening.vertices[0], strict=True),
                "s--",
                color="#ab5800",
                lw=1.4,
                ms=3,
            )
    ax.set(xlim=(lft, right), ylim=(bottom, top), aspect="equal")
    ax.set_axis_off()
    legend = "Solid red: trace     Dashed blue: scale reference"
    if isinstance(report, AreaMeasurement) and report.openings:
        legend += "     Dashed amber: deducted opening"
    fig.text(0.05, 0.084, legend, size=10)
    fig.text(0.05, 0.053, f"Rendered source: {source_name}   |   Page {frame.page}", size=9)
    fig.text(0.05, 0.028, f"SHA-256  {frame.source_sha256}", size=8)
    pdf.savefig(fig, dpi=220)


def export_review(page, report: Measurement, source_name: str, output: Path) -> None:
    try:
        from matplotlib import rc_context
        from matplotlib.backends.backend_pdf import PdfPages
    except ImportError as exc:
        raise ValueError("PDF highlights require the draw extra") from exc
    if output.suffix.lower() != ".pdf":
        raise ValueError("choose a .pdf destination for the marked sheet")
    if output.exists():
        raise FileExistsError(f"Output already exists: {output}")
    frame = report.frame
    trace = list(report.line) if isinstance(report, LengthMeasurement) else report.vertices
    if isinstance(report, AreaMeasurement):
        trace = [*trace, trace[0]]
    with TemporaryDirectory(dir=output.parent) as temp:
        staged = Path(temp) / "review.pdf"
        with rc_context({"text.parse_math": False, "text.usetex": False}), PdfPages(staged) as pdf:
            _draw_page(
                pdf,
                page,
                report,
                trace,
                (0, 0, frame.width, frame.height),
                source_name,
                "Measurement review",
            )
            _draw_page(
                pdf, page, report, trace, _detail_bounds(trace, frame), source_name, "Trace detail"
            )
        os.link(staged, output)
