"""Headless and point-and-click PDF calibration and measurement commands."""

from __future__ import annotations

import sys
from argparse import Namespace
from contextlib import closing
from pathlib import Path

from ..core.image_setup import image_setup
from ..core.pdf_measure import (
    UNITS,
    AreaMeasurement,
    CalibrationSet,
    Measurement,
    ViewportCalibration,
    open_pdf_page,
    parse_reference_distance,
)
from ..core.review_measure import area, document_calibration, length, path_length
from ..core.sheet_manifest import save_sidecar
from ..models.pdf_page import Point
from .formatters import model_json


def _pick_open_path(fig, ax) -> list[Point]:
    from matplotlib.backend_bases import MouseButton

    vertices: list[Point] = []
    (line,) = ax.plot([], [], "o-", color="tab:blue", markersize=4)

    def redraw():
        line.set_data([x for x, _ in vertices], [y for _, y in vertices])
        fig.canvas.draw_idle()

    def undo():
        if vertices:
            vertices.pop()
            redraw()

    def click(event):
        if event.inaxes is not ax or not fig.canvas.widgetlock.available(line):
            return
        if event.button == MouseButton.RIGHT:
            undo()
        elif event.button == MouseButton.MIDDLE:
            fig.canvas.stop_event_loop()
        elif event.button == MouseButton.LEFT:
            vertices.append((event.xdata, event.ydata))
            redraw()

    def key(event):
        if event.key == "enter":
            fig.canvas.stop_event_loop()
        elif event.key in ("backspace", "delete"):
            undo()

    fig.canvas.mpl_connect("button_press_event", click)
    fig.canvas.mpl_connect("key_press_event", key)
    fig.show()
    fig.canvas.start_event_loop(0)
    return vertices


def pick_pdf_points(
    page, frame, prompt: str, viewports=(), *, polygon=False, open_path=False, outlines=()
):
    try:
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise ValueError(
            "point picking requires the draw extra and a desktop display. " + image_setup("draw")
        ) from exc
    fig, ax = plt.subplots(figsize=(10, 8))
    try:
        if not fig.canvas.required_interactive_framework:
            raise ValueError("point picking needs a desktop display or explicit coordinates")
        with closing(page.render(scale=min(3.0, 2400 / max(frame.width, frame.height)))) as bitmap:
            image = bitmap.to_pil().convert("RGB")
        ax.imshow(image, origin="upper", extent=(0, frame.width, frame.height, 0))
        for x0, y0, x1, y1 in viewports:
            ax.plot([x0, x1, x1, x0, x0], [y0, y0, y1, y1, y0], color="tab:orange")
        for ring in outlines:
            xs, ys = zip(*ring, ring[0], strict=True)
            ax.plot(xs, ys, color="tab:blue", linestyle="--")
        ax.set_title(prompt)
        ax.set_xlabel("Displayed PDF page units")
        cancelled = False

        def cancel(_event):
            nonlocal cancelled
            cancelled = True
            fig.canvas.stop_event_loop()

        fig.canvas.mpl_connect("close_event", cancel)
        fig.canvas.mpl_connect(
            "key_press_event", lambda event: cancel(event) if event.key == "escape" else None
        )
        points = (
            _pick_open_path(fig, ax) if open_path else fig.ginput(-1 if polygon else 2, timeout=0)
        )
        if cancelled or len(points) < (3 if polygon else 2):
            raise ValueError("point selection cancelled")
        return tuple(value for point in points for value in point)
    finally:
        plt.close(fig)


def _trace_vertices(args, page, frame, regions, *, open_path=False):
    if args.vertex:
        return [(x, y) for x, y in args.vertex]
    if open_path:
        coords = pick_pdf_points(
            page,
            frame,
            "Click the start, bends and end. Right-click undoes, Enter finishes, Esc cancels.",
            regions,
            open_path=True,
        )
    else:
        coords = pick_pdf_points(
            page,
            frame,
            "Click the boundary in order. Enter finishes, Esc cancels.",
            regions,
            polygon=True,
        )
    return list(zip(coords[::2], coords[1::2], strict=True))


def _trace_area(args, page, frame, records, regions) -> AreaMeasurement:
    vertices = _trace_vertices(args, page, frame, regions)
    openings: list[list[Point]] = []
    for number, coords in enumerate(args.opening or (), start=1):
        if not coords:
            coords = pick_pdf_points(
                page,
                frame,
                f"Click opening {number} in order. Enter finishes, Esc cancels.",
                regions,
                polygon=True,
                outlines=[vertices, *openings],
            )
        if len(coords) < 6 or len(coords) % 2:
            raise ValueError(f"opening {number} needs at least three complete X Y pairs")
        openings.append(list(zip(coords[::2], coords[1::2], strict=True)))
    return area(frame, vertices, records, args.unit, openings=openings)


def _quantity_summary(report: Measurement) -> str:
    if not isinstance(report, AreaMeasurement):
        return f"{report.physical_length:.8g} {report.unit}"
    quantity = f"{report.physical_area:.8g} {report.unit}"
    if report.openings:
        return (
            f"{quantity} net ({report.gross_area:.8g} {report.unit} gross, "
            f"{report.deducted_area:.8g} {report.unit} deducted)"
        )
    return quantity


def cmd_pdf_measure(args: Namespace) -> int:
    try:
        with open_pdf_page(args.source, args.page) as (frame, page):
            if args.command == "calibrate-pdf":
                distance = parse_reference_distance(args.distance, args.unit)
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
                    distance=distance,
                    unit=args.unit,
                )
                existing = (
                    document_calibration(args.extend, frame, page).viewports if args.extend else []
                )
                save_sidecar(
                    CalibrationSet(schema_version=1, viewports=[*existing, record]), args.output
                )
                print(f"Saved calibration to {args.output}")
            else:
                records = document_calibration(args.calibration, frame, page).viewports
                regions = [r.viewport for r in records if r.frame == frame]
                if not regions:
                    raise ValueError("this page has no confirmed viewport")
                report: Measurement
                if args.command == "measure-area-pdf":
                    report = _trace_area(args, page, frame, records, regions)
                elif args.command == "measure-path-pdf":
                    vertices = _trace_vertices(args, page, frame, regions, open_path=True)
                    report = path_length(frame, vertices, records, args.unit)
                else:
                    x0, y0, x1, y1 = args.line or pick_pdf_points(
                        page, frame, "Select the line to measure", regions
                    )
                    report = length(frame, ((x0, y0), (x1, y1)), records, args.unit)
                if args.output:
                    save_sidecar(report, args.output)
                print(model_json(report) if args.json else _quantity_summary(report))
    except (ValueError, OSError, ImportError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    return 0


def add_pdf_measure_commands(sub):
    from .pdf_change import add_pdf_change_commands
    from .review_pdf import cmd_review_pdf

    add_pdf_change_commands(sub)

    review = sub.add_parser("review-pdf-measurement", help="Verify a saved PDF length or area")
    review.add_argument("report", type=Path, help="JSON from a PDF measurement command")
    review.add_argument("--source", type=Path, required=True, help="Original PDF drawing")
    review.add_argument("--calibration", type=Path, required=True, help="Full calibration JSON")
    review.add_argument(
        "--rules", type=Path, help="Apply a versioned project ruleset to the replayed trace"
    )
    output = review.add_mutually_exclusive_group()
    output.add_argument("--packet", type=Path, help="Save a project review ZIP with --rules")
    output.add_argument("--pdf", type=Path, help="Save a new marked sheet and trace detail")
    output.add_argument(
        "--export-evidence",
        type=Path,
        help="Save new measurement evidence or rule findings as JSON",
    )
    output.add_argument(
        "--check-evidence",
        type=Path,
        help="Replay measurement evidence or rule findings against these inputs",
    )
    review.set_defaults(handler=cmd_review_pdf)
    calibrate = sub.add_parser(
        "calibrate-pdf", help="Confirm a two-point scale inside a PDF viewport"
    )
    measure = sub.add_parser("measure-pdf", help="Measure a length inside a confirmed PDF viewport")
    route = sub.add_parser(
        "measure-path-pdf", help="Measure a routed length through ordered bends on a calibrated PDF"
    )
    area = sub.add_parser(
        "measure-area-pdf", help="Measure a traced polygon inside a confirmed PDF viewport"
    )
    area.add_argument(
        "--opening",
        nargs="*",
        type=float,
        action="append",
        metavar="COORD",
        help="Supply X Y pairs or leave empty to click an interior outline. Repeat per opening.",
    )
    area.add_argument(
        "--vertex",
        nargs=2,
        type=float,
        action="append",
        metavar=("X", "Y"),
        help="Boundary vertex in order (repeat at least three times, or click on page)",
    )
    route.add_argument(
        "--vertex",
        nargs=2,
        type=float,
        action="append",
        metavar=("X", "Y"),
        help="Start, bends and end, in order (repeat at least twice, or click on the page)",
    )
    for parser in (calibrate, measure, route, area):
        parser.add_argument("source", type=Path)
        parser.add_argument("--page", type=int, default=1, help="One-based PDF page (default 1)")
        parser.add_argument("--unit", choices=tuple(UNITS), required=True)
        parser.set_defaults(handler=cmd_pdf_measure)
    calibrate.add_argument(
        "--extend", type=Path, help="Include viewports from an existing calibration file"
    )
    calibrate.add_argument(
        "--distance",
        required=True,
        help="Known length in --unit or a printed dimension such as 2 400 mm or 12′-6 1/2″",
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
    for parser in (measure, route, area):
        parser.add_argument("--output", type=Path, help="Save evidence as a new UTF-8 JSON file")
        parser.add_argument(
            "--calibration",
            required=True,
            type=Path,
            help="Reviewed viewport calibration JSON",
        )
        parser.add_argument(
            "--json",
            action="store_true",
            help="Include source coordinates and calibration evidence",
        )
