"""Compare calibrated PDF measurements and replay a saved change from both originals."""

from __future__ import annotations

import csv
import sys
from argparse import Namespace
from pathlib import Path
from typing import cast

from ..core.pdf_measure import UNITS, Unit, read_evidence_json, read_measurement
from ..core.pdf_quantity_change import PdfQuantityChange, compare_pdf_measurements
from ..core.sheet_manifest import new_text_output, save_sidecar
from .formatters import model_json, spreadsheet_text


def _save_change(change: PdfQuantityChange, output: Path, before: Path, after: Path) -> None:
    if output.suffix.lower() == ".json":
        save_sidecar(change, output)
    elif output.suffix.lower() == ".csv":
        with new_text_output(output) as stream:
            writer = csv.writer(stream, quoting=csv.QUOTE_NONNUMERIC, lineterminator="\n")
            writer.writerow(
                [
                    "Scope",
                    "Unit",
                    "Before",
                    "After",
                    "Delta",
                    "Before PDF",
                    "Before SHA-256",
                    "Before page",
                    "After PDF",
                    "After SHA-256",
                    "After page",
                ]
            )
            writer.writerow(
                [
                    spreadsheet_text(change.scope),
                    change.unit,
                    change.before_quantity,
                    change.after_quantity,
                    change.delta,
                    spreadsheet_text(before.name),
                    change.before.frame.source_sha256,
                    change.before.frame.page,
                    spreadsheet_text(after.name),
                    change.after.frame.source_sha256,
                    change.after.frame.page,
                ]
            )
    else:
        raise ValueError("choose a .json evidence file or .csv spreadsheet")


def cmd_pdf_change(args: Namespace) -> int:
    try:
        saved = None
        if args.command == "review-pdf-change":
            saved = PdfQuantityChange.model_validate(read_evidence_json(args.change))
            unit = saved.unit.removesuffix("2")
            if unit not in UNITS:
                raise ValueError("unknown comparison unit")
            before, after, scope, decimals = saved.before, saved.after, saved.scope, saved.decimals
        else:
            before, after = read_measurement(args.before), read_measurement(args.after)
            scope, decimals, unit = args.scope, args.decimals, args.unit
        change = compare_pdf_measurements(
            before,
            after,
            before_source=args.before_source,
            after_source=args.after_source,
            before_calibration=args.before_calibration,
            after_calibration=args.after_calibration,
            unit=cast(Unit, unit),
            scope=scope,
            decimals=decimals,
        )
        if saved is not None and saved != change:
            raise ValueError("saved quantity change differs from the source-verified comparison")
        if args.output:
            _save_change(change, args.output, args.before_source, args.after_source)
        if args.json:
            print(model_json(change))
        else:
            prefix = "Verified " if saved is not None else ""
            print(
                f"{prefix}{change.before_quantity} -> {change.after_quantity} {change.unit} "
                f"(change {change.delta:+f} {change.unit})"
            )
    except (ValueError, OSError, ImportError, ArithmeticError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    return 0


def add_pdf_change_commands(sub):
    compare = sub.add_parser(
        "compare-pdf-measurements",
        help="Compare verified quantities for the same scope on two PDF revisions",
    )
    compare.add_argument("before", type=Path, help="Saved measurement on the issued PDF")
    compare.add_argument("after", type=Path, help="Saved measurement on the revised PDF")
    compare.add_argument(
        "--scope", required=True, help="Scope selected by the reviewer on both drawings"
    )
    compare.add_argument(
        "--unit", choices=tuple(UNITS), required=True, help="Common length unit (squared for areas)"
    )
    compare.add_argument(
        "--decimals",
        type=int,
        choices=range(7),
        default=2,
        help="Decimal places for the two quantities and their difference (default 2)",
    )
    review = sub.add_parser(
        "review-pdf-change",
        help="Replay a saved PDF quantity change from both original PDFs and calibration files",
    )
    review.add_argument("change", type=Path, help="Comparison JSON from compare-pdf-measurements")
    for parser in (compare, review):
        for side in ("before", "after"):
            parser.add_argument(
                f"--{side}-source", type=Path, required=True, help=f"Original {side} PDF"
            )
            parser.add_argument(
                f"--{side}-calibration",
                type=Path,
                required=True,
                help=f"Complete {side} calibration JSON",
            )
        parser.add_argument(
            "--json", action="store_true", help="Print the full comparison evidence"
        )
        parser.add_argument(
            "--output", type=Path, help="Save a new .json evidence file or .csv spreadsheet"
        )
        parser.set_defaults(handler=cmd_pdf_change)
