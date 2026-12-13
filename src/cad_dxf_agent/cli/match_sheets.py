"""Compare the sheet inventories of two drawing revisions."""

import sys
from argparse import Namespace
from pathlib import Path

from ..core.comparison.sheet_replay import resume_sheet_report
from ..core.comparison.sheets import match_sheets
from ..core.sheet_manifest import build_manifest, save_sidecar
from .formatters import model_json


def cmd_match_sheets(args: Namespace) -> int:
    try:
        if args.resume:
            if args.before_label or args.after_label:
                raise ValueError("Saved sheet reports supply their own reviewed labels.")
            decisions = [] if args.clear_pairs else args.pair
            report = resume_sheet_report(args.resume, args.before, args.after, decisions)
        else:
            if args.clear_pairs:
                raise ValueError("--clear-pairs requires --resume")
            old = build_manifest(args.before, label_files=tuple(args.before_label))
            new = build_manifest(args.after, label_files=tuple(args.after_label))
            report = match_sheets(old, new, args.pair or [])
        if args.output:
            save_sidecar(report, args.output)
    except (OSError, ValueError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(model_json(report))
    else:
        reviewers = sum(entry.method == "reviewer" for entry in report.matches)
        print(
            f"{len(report.matches)} pairs ({reviewers} reviewer-confirmed) "
            f"across {len(report.before.sheets)} before and {len(report.after.sheets)} after sheets"
        )
        for match in report.matches:
            print(f"  {match.before} -> {match.after} ({match.method})")
            for field, (previous, current) in match.label_changes.items():
                print(f"    {field}: {previous} -> {current}")
        for side, entries in [
            ("before", report.unresolved_before),
            ("after", report.unresolved_after),
        ]:
            for entry in entries:
                print(f"  Review {side} {entry.sheet}: {entry.reason.replace('_', ' ')}")
    return 0


def add_match_sheets_command(sub):
    parser = sub.add_parser("match-sheets", help="Pair sheets across two DXF or PDF revisions")
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    for side in ("before", "after"):
        parser.add_argument(
            f"--{side}-label",
            type=Path,
            action="append",
            default=[],
            help=f"Reviewed printed label for the {side} PDF (repeatable)",
        )
    parser.add_argument(
        "--resume",
        type=Path,
        metavar="REPORT",
        help="Verify a saved report against both original drawings and restore its decisions",
    )
    decisions = parser.add_mutually_exclusive_group()
    decisions.add_argument(
        "--clear-pairs",
        action="store_true",
        help="Remove all reviewer pairs after verifying a saved report",
    )
    decisions.add_argument(
        "--pair",
        nargs=2,
        action="append",
        metavar=("BEFORE", "AFTER"),
        help="Confirm a pair, e.g. page:2 layout:A101 (repeatable; replaces saved pairs on resume)",
    )
    parser.add_argument("--output", type=Path, help="Write a new JSON correspondence report")
    parser.add_argument(
        "--json", action="store_true", help="Print the full report and both source manifests"
    )
    parser.set_defaults(handler=cmd_match_sheets)
