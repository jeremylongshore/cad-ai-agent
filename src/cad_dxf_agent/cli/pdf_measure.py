"""Headless and point-and-click PDF calibration and measurement commands."""

from __future__ import annotations

import sys
from argparse import Namespace
from contextlib import closing
from pathlib import Path

from ..core.pdf_measure import (
    UNITS,
    CalibrationSet,
    ViewportCalibration,
    measure_length,
    open_pdf_page,
)
from ..core.sheet_manifest import save_sidecar
from .formatters import model_json


def pick_pdf_points(page, frame, prompt: str, viewports=()):
    try:
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise ValueError("point picking requires the draw extra and a desktop display") from exc
    fig, ax = plt.subplots(figsize=(10, 8))
    try:
        if not fig.canvas.required_interactive_framework:
            raise ValueError("point picking needs a desktop display or explicit coordinates")
        with closing(page.render(scale=min(3.0, 2400 / max(frame.width, frame.height)))) as bitmap:
            image = bitmap.to_pil().convert("RGB")
        ax.imshow(image, origin="upper", extent=(0, frame.width, frame.height, 0))
        for x0, y0, x1, y1 in viewports:
            ax.plot([x0, x1, x1, x0, x0], [y0, y0, y1, y1, y0], color="tab:orange")
        ax.set_title(prompt)
        ax.set_xlabel("Displayed PDF page units")
        fig.canvas.mpl_connect("close_event", lambda _event: fig.canvas.stop_event_loop())
        points = fig.ginput(2, timeout=0)
        if len(points) != 2:
            raise ValueError("point selection cancelled")
        return (*points[0], *points[1])
    finally:
        plt.close(fig)


def cmd_pdf_measure(args: Namespace) -> int:
    try:
        with open_pdf_page(args.source, args.page) as (frame, page):
            if args.command == "calibrate-pdf":
                x0, y0, x1, y1 = args.viewport or pick_pdf_points(
                    page, frame, "Select two opposite viewport corners"
                )
                viewport = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
                x0, y0, x1, y1 = args.reference or pick_pdf_points(
                    page, frame, "Select the endpoints of the known dimension", [viewport]
                )
                record = ViewportCalibration(
                    frame=frame,
                    viewport=viewport,
                    reference=((x0, y0), (x1, y1)),
                    distance=args.distance,
                    unit=args.unit,
                )
                existing = CalibrationSet.read(args.extend, frame).viewports if args.extend else []
                save_sidecar(
                    CalibrationSet(schema_version=1, viewports=[*existing, record]), args.output
                )
                print(f"Saved calibration to {args.output}")
            else:
                records = CalibrationSet.read(args.calibration, frame).viewports
                regions = [r.viewport for r in records if r.frame == frame]
                if not regions:
                    raise ValueError("this page has no confirmed viewport")
                x0, y0, x1, y1 = args.line or pick_pdf_points(
                    page, frame, "Select the line to measure", regions
                )
                result = measure_length(frame, ((x0, y0), (x1, y1)), records, args.unit)
                print(
                    model_json(result)
                    if args.json
                    else f"{result.physical_length:.8g} {result.unit}"
                )
    except (ValueError, OSError, ImportError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    return 0


def add_pdf_measure_commands(sub):
    calibrate = sub.add_parser(
        "calibrate-pdf", help="Confirm a two-point scale inside a PDF viewport"
    )
    measure = sub.add_parser("measure-pdf", help="Measure a length inside a confirmed PDF viewport")
    for parser in (calibrate, measure):
        parser.add_argument("source", type=Path)
        parser.add_argument("--page", type=int, default=1, help="One-based PDF page (default 1)")
        parser.add_argument("--unit", choices=tuple(UNITS), required=True)
        parser.set_defaults(handler=cmd_pdf_measure)
    calibrate.add_argument(
        "--extend", type=Path, help="Include viewports from an existing calibration file"
    )
    calibrate.add_argument(
        "--distance", type=float, required=True, help="Known real-world reference length"
    )
    calibrate.add_argument(
        "--output", type=Path, required=True, help="Write a new calibration JSON file"
    )
    calibrate.add_argument(
        "--viewport",
        nargs=4,
        type=float,
        metavar=("X1", "Y1", "X2", "Y2"),
        help="Opposite viewport corners (default: click on page)",
    )
    calibrate.add_argument(
        "--reference",
        nargs=4,
        type=float,
        metavar=("X1", "Y1", "X2", "Y2"),
        help="Reference endpoints (default: click on page)",
    )
    measure.add_argument(
        "--line",
        nargs=4,
        type=float,
        metavar=("X1", "Y1", "X2", "Y2"),
        help="Segment endpoints (default: click on page)",
    )
    measure.add_argument(
        "--calibration",
        required=True,
        type=Path,
        help="Reviewed viewport calibration JSON",
    )
    measure.add_argument(
        "--json", action="store_true", help="Include source coordinates and calibration evidence"
    )
