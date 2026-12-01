"""Export signed model-space quantities for a drawing revision."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import TextIO

from ezdxf.lldxf.const import DXFError

from ..core.sheet_manifest import new_text_output, save_sidecar
from ..core.takeoff_comparison import QuantitySource, TakeoffComparison, compare_takeoff
from ..core.takeoff_engine import TAKEOFF_UNITS
from .formatters import spreadsheet_text


def _coverage(source: QuantitySource) -> str:
    parts = [f"{kind} ({count})" for kind, count in source.unmeasured_model_entities.items()]
    parts += [f"unsupported in file: {kind}" for kind in source.unsupported_types_in_file]
    parts += source.room_warnings
    return ", ".join(parts)


def _text(message: str, *, stream: TextIO | None = None) -> None:
    stream = sys.stdout if stream is None else stream
    encoding = stream.encoding or "utf-8"
    try:
        message.encode(encoding)
    except UnicodeEncodeError:
        fallback = message.replace(" → ", " -> ").replace(" — ", " - ")
        message = fallback.encode(encoding, "backslashreplace").decode(encoding)
    print(message, file=stream)


def _write_csv(report: TakeoffComparison, stream: TextIO) -> None:
    writer = csv.writer(stream, lineterminator="\n", quoting=csv.QUOTE_NONNUMERIC)
    writer.writerow(
        [
            "Row ID",
            "Category",
            "Scope",
            "Unit",
            "Before",
            "After",
            "Delta",
            "Status",
            "Before SHA-256",
            "After SHA-256",
        ]
    )
    for row in report.rows:
        writer.writerow(
            [
                row.row_id,
                row.category.value,
                spreadsheet_text(row.scope),
                row.unit,
                row.before,
                row.after,
                row.delta,
                row.status,
                report.before.sha256,
                report.after.sha256,
            ]
        )


def _summary(report: TakeoffComparison) -> None:
    _text(f"{report.before.filename} → {report.after.filename} (Model)")
    for row in report.rows:
        if row.status != "unchanged":
            difference = f"{row.delta:+.2f}" if row.delta is not None else "review"
            before = "unavailable" if row.before is None else f"{row.before:.2f}"
            after = "unavailable" if row.after is None else f"{row.after:.2f}"
            _text(
                f"{row.scope} [{row.category.value}]: {before} → {after} ({difference} {row.unit})"
            )
    unchanged = sum(r.status == "unchanged" for r in report.rows)
    _text(f"{len(report.rows)} scopes, {unchanged} unchanged")


def _compare(args: argparse.Namespace) -> int:
    mode = args.format
    try:
        if args.output:
            extension = args.output.suffix.lower().lstrip(".")
            if extension not in {"csv", "json"} or mode not in {"text", extension}:
                raise ValueError("Use a .json or .csv output path matching the requested format")
            mode = extension
        report = compare_takeoff(args.before, args.after, unit=args.unit, join_mm=args.join_mm)
        if args.output:
            if mode == "json":
                save_sidecar(report, args.output)
            else:
                with new_text_output(args.output) as stream:
                    _write_csv(report, stream)
            _text(f"Saved {args.output}")
        elif mode == "json":
            encoded = report.model_dump_json(indent=2)
            try:
                encoded.encode(sys.stdout.encoding or "utf-8")
            except UnicodeEncodeError:
                encoded = json.dumps(report.model_dump(mode="json"), indent=2)
            print(encoded)
        elif mode == "csv":
            # Refuse before the header if this stream cannot represent a drawing's labels.
            for row in report.rows:
                row.scope.encode(sys.stdout.encoding or "utf-8")
            _write_csv(report, sys.stdout)
        else:
            _summary(report)
    except UnicodeEncodeError:
        _text("cad-analyze: Save a UTF-8 CSV with --output quantities.csv", stream=sys.stderr)
        return 2
    except (OSError, ValueError, DXFError) as exc:
        _text(f"cad-analyze: {exc}", stream=sys.stderr)
        return 2
    if mode != "json":
        for label, source in (("Before", report.before), ("After", report.after)):
            if info := _coverage(source):
                _text(
                    f"{label} — outside measured scope or requiring review: {info}",
                    stream=sys.stderr,
                )
    return 0


def add_compare_takeoff_command(sub) -> None:
    parser = sub.add_parser("compare-takeoff", help="Compare signed model-space DXF quantities")
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument(
        "--unit", required=True, choices=TAKEOFF_UNITS, help="Common physical output unit"
    )
    parser.add_argument(
        "--join-mm", type=float, default=0.5, help="Room boundary tolerance in mm (default: 0.5)"
    )
    parser.add_argument("--output", type=Path, help="Save a new UTF-8 .json or .csv schedule")
    formats = parser.add_mutually_exclusive_group()
    formats.add_argument(
        "--json",
        dest="format",
        action="store_const",
        const="json",
        help="Include source hashes, all contributing handles and coverage",
    )
    formats.add_argument(
        "--csv", dest="format", action="store_const", const="csv", help="Export signed numeric rows"
    )
    parser.set_defaults(handler=_compare, format="text")
