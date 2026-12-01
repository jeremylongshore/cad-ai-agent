"""Export signed model-space quantities for a drawing revision."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from ezdxf.lldxf.const import DXFError

from ..core.takeoff_comparison import QuantitySource, compare_takeoff
from ..core.takeoff_engine import TAKEOFF_UNITS
from .formatters import spreadsheet_text


def _coverage(source: QuantitySource) -> str:
    parts = [f"{kind} ({count})" for kind, count in source.unmeasured_model_entities.items()]
    parts += [f"unsupported in file: {kind}" for kind in source.unsupported_types_in_file]
    parts += source.room_warnings
    return ", ".join(parts)


def _compare(args: argparse.Namespace) -> int:
    try:
        report = compare_takeoff(args.before, args.after, unit=args.unit, join_mm=args.join_mm)
    except (OSError, ValueError, DXFError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(report.model_dump_json(indent=2))
    elif args.csv:
        writer = csv.writer(sys.stdout, lineterminator="\n", quoting=csv.QUOTE_NONNUMERIC)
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
    else:
        print(f"{report.before.filename} → {report.after.filename} (Model)")
        for row in report.rows:
            if row.status != "unchanged":
                difference = f"{row.delta:+.2f}" if row.delta is not None else "review"
                before = "unavailable" if row.before is None else f"{row.before:.2f}"
                after = "unavailable" if row.after is None else f"{row.after:.2f}"
                print(
                    f"{row.scope} [{row.category.value}]: {before} → {after} "
                    f"({difference} {row.unit})"
                )
        unchanged = sum(r.status == "unchanged" for r in report.rows)
        print(f"{len(report.rows)} scopes, {unchanged} unchanged")
    if not args.json:
        for label, source in (("Before", report.before), ("After", report.after)):
            if info := _coverage(source):
                print(
                    f"{label} — outside measured scope or requiring review: {info}", file=sys.stderr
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
    formats = parser.add_mutually_exclusive_group()
    formats.add_argument(
        "--json",
        action="store_true",
        help="Include source hashes, all contributing handles and coverage",
    )
    formats.add_argument(
        "--csv", action="store_true", help="Write all signed numeric rows to stdout"
    )
    parser.set_defaults(handler=_compare)
