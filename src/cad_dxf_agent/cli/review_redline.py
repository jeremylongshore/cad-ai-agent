"""Preview one source markup or explicitly apply its replayed proposal to a new DXF."""

from __future__ import annotations

import sys
from argparse import Namespace
from pathlib import Path

from ..core.review_jobs import RedlineRequest
from ..core.sheet_manifest import save_sidecar
from ..llm.review_redline import AppliedRedline, review_redline
from .control_points import parse_control_points
from .formatters import model_json


def _run(args: Namespace, *, locate: bool) -> int:
    try:
        if not locate and args.approve and args.save_preview:
            raise ValueError("Use --approve PREVIEW with --output NEW.dxf and no other selection.")
        request = RedlineRequest(
            pdf=args.pdf,
            drawing=args.drawing,
            page=args.page,
            slot=args.slot,
            controls=parse_control_points(args.control),
            registration=args.registration,
            locate=locate,
            handle=None if locate else args.handle,
            registered_handle=None if locate else args.registered_handle,
            approve=None if locate else args.approve,
            output=None if locate else args.output,
        )
        result = review_redline(request)
        sidecar = args.save_report if locate else args.save_preview
        if sidecar:
            save_sidecar(result, sidecar)
        print(model_json(result))
        return (
            0 if isinstance(result, AppliedRedline) or result.status in ("ready", "located") else 1
        )
    except (ValueError, OSError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2


def run_review_redline(args: Namespace) -> int:
    return _run(args, locate=False)


def run_locate_redline(args: Namespace) -> int:
    return _run(args, locate=True)


def add_redline_command(sub) -> None:
    command = sub.add_parser(
        "review-redline", help="Review a native DXF edit sourced from a PDF comment"
    )
    command.add_argument("pdf", type=Path, help="Issued PDF with native review comments")
    command.add_argument("drawing", type=Path, help="Native DXF to review")
    command.add_argument("--page", type=int, help="One-based PDF page number")
    command.add_argument("--slot", type=int, help="Annotation slot from pdf-markups")
    selection = command.add_mutually_exclusive_group()
    selection.add_argument(
        "--registered-handle", help="Select a handle intersecting the registered comment"
    )
    selection.add_argument("--handle", help="Select the intended native DXF handle")
    command.add_argument(
        "--save-preview", type=Path, help="Save the source-bound proposal to new JSON"
    )
    command.add_argument(
        "--approve", type=Path, help="Replay and approve a previously saved preview"
    )
    command.add_argument("--output", type=Path, help="Save the approved edited copy to a new DXF")
    command.set_defaults(handler=run_review_redline)

    locate = sub.add_parser(
        "locate-redline", help="Locate a PDF comment in native model coordinates"
    )
    locate.add_argument("pdf", type=Path)
    locate.add_argument("drawing", type=Path)
    locate.add_argument("--page", type=int, required=True)
    locate.add_argument("--slot", type=int, required=True)
    locate.add_argument(
        "--save-report", type=Path, help="Save the source-bound location to new JSON"
    )
    locate.set_defaults(handler=run_locate_redline)

    for parser in (command, locate):
        source = parser.add_mutually_exclusive_group()
        source.add_argument(
            "--registration", type=Path, help="Reuse points from a saved manual comment location"
        )
        source.add_argument(
            "--control",
            action="append",
            metavar="PX,PY:MX,MY",
            help="Pair displayed sheet XY with native model XY; repeat for each point",
        )
