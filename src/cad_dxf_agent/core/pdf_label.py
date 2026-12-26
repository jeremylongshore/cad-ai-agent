"""Local OCR for a selected region of the displayed PDF page."""

import shutil
import subprocess
from contextlib import closing
from io import BytesIO

from ..models.pdf_page import LabelRegion


def render_label_region(page, source: LabelRegion) -> bytes:
    left, top, right, bottom = source.region
    width, height = source.frame.width, source.frame.height
    scale = min(4.0, 3000 / max(right - left, bottom - top), 1_000_000 / max(width, height))
    crop = (left, height - bottom, width - right, top)
    if min(right - left, bottom - top) * scale < 2:
        raise ValueError("label region is too small to render")
    with closing(page.render(scale=scale, crop=crop)) as bitmap:
        buffer = BytesIO()
        bitmap.to_pil().convert("L").save(buffer, format="PNG")
    return buffer.getvalue()


def recognize_label(image: bytes) -> str:
    executable = shutil.which("tesseract")
    if not executable:
        raise ValueError(
            "install Tesseract with English data for OCR, or transcribe the label manually"
        )
    try:
        result = subprocess.run(  # noqa: S603 - resolved local engine and fixed argv, PNG on stdin
            [executable, "stdin", "stdout", "-l", "eng", "--psm", "7"],
            input=image,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(
            "OCR timed out; use a smaller region or transcribe the label manually"
        ) from exc
    if result.returncode:
        raise ValueError(
            "OCR failed; check the local English language data or transcribe the label manually"
        )
    value = " ".join(result.stdout.decode("utf-8", errors="replace").split())
    if not value:
        raise ValueError(
            "OCR found no text in this region; check the selection or transcribe the label manually"
        )
    return value
