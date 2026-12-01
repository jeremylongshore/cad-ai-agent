"""Read a printed PDF sheet label and record the reviewer's confirmed transcription."""

import json
import math
import shutil
import subprocess
import sys
from argparse import Namespace
from contextlib import closing
from io import BytesIO
from pathlib import Path

from ..core.pdf_measure import open_pdf_page
from ..core.sheet_manifest import save_sidecar
from ..models.pdf_page import LabelRegion, ReviewedLabel
from .pdf_measure import pick_pdf_points


def _suggest(page, source: LabelRegion) -> str:
    executable = shutil.which("tesseract")
    if not executable:
        raise ValueError(
            "install Tesseract with English data for OCR, or transcribe with --confirm-text"
        )
    left, top, right, bottom = source.region
    width, height = source.frame.width, source.frame.height
    scale = min(4.0, 3000 / max(right - left, bottom - top), 1_000_000 / max(width, height))
    crop = (left, height - bottom, width - right, top)
    if min(right - left, bottom - top) * scale < 2:
        raise ValueError("label region is too small to render")
    with closing(page.render(scale=scale, crop=crop)) as bitmap:
        buffer = BytesIO()
        bitmap.to_pil().convert("L").save(buffer, format="PNG")
    try:
        result = subprocess.run(  # noqa: S603 - resolved local engine and fixed argv, PNG on stdin
            [executable, "stdin", "stdout", "-l", "eng", "--psm", "7"],
            input=buffer.getvalue(),
            capture_output=True,
            timeout=30,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("OCR timed out; use a smaller region or --confirm-text") from exc
    if result.returncode:
        raise ValueError("OCR failed; check the local English language data or use --confirm-text")
    value = " ".join(result.stdout.decode("utf-8", errors="replace").split())
    if not value:
        raise ValueError(
            "OCR found no text in this region; check the selection or use --confirm-text"
        )
    return value


def cmd_read_label(args: Namespace) -> int:
    try:
        if (args.confirm_text is None) != (args.output is None):
            raise ValueError("--confirm-text and --output must be supplied together")
        with open_pdf_page(args.source, args.page) as (frame, page):
            x0, y0, x1, y1 = args.region or pick_pdf_points(
                page, frame, "Select opposite corners around the printed label"
            )
            if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
                raise ValueError("label coordinates must be finite")
            source = LabelRegion(
                frame=frame,
                field=args.field,
                region=(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)),
            )
            if args.confirm_text is None:
                value = _suggest(page, source)
                print(
                    json.dumps(
                        {**source.model_dump(), "status": "suggested", "text": value}, indent=2
                    )
                )
            else:
                label = ReviewedLabel(
                    **source.model_dump(),
                    schema_version=1,
                    status="reviewed",
                    text=args.confirm_text,
                )
                save_sidecar(label, args.output)
                print(f"Saved reviewed {label.field} to {args.output}")
    except (ValueError, OSError, ImportError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    return 0


def add_sheet_label_command(sub):
    parser = sub.add_parser("read-label", help="Suggest or confirm a printed PDF sheet label")
    parser.add_argument("source", type=Path)
    parser.add_argument("--page", type=int, default=1, help="One-based PDF page")
    parser.add_argument("--field", choices=["sheet_number", "sheet_title"], required=True)
    parser.add_argument(
        "--region",
        nargs=4,
        type=float,
        metavar=("X0", "Y0", "X1", "Y1"),
        help="Opposite corners in displayed page units (default: click on page)",
    )
    parser.add_argument(
        "--confirm-text", help="Reviewer-verified transcription of the selected region"
    )
    parser.add_argument("--output", type=Path, help="New reviewed label JSON file")
    parser.set_defaults(handler=cmd_read_label)
