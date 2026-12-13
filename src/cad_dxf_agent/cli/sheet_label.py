"""Read a printed PDF sheet label and record the reviewer's confirmed transcription."""

import json
import math
import sys
from argparse import Namespace
from pathlib import Path

from ..core.pdf_label import recognize_label, render_label_region
from ..core.pdf_measure import open_pdf_page
from ..core.sheet_manifest import save_sidecar
from ..models.pdf_page import LabelRegion, ReviewedLabel
from .pdf_measure import pick_pdf_points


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
                try:
                    value = recognize_label(render_label_region(page, source))
                except ValueError as exc:
                    raise ValueError(f"{exc}. To transcribe, use --confirm-text.") from exc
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
