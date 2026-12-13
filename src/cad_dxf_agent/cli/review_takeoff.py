"""Review and export an estimator's quantity decisions without a server."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path
from typing import TextIO

from ezdxf.lldxf.const import DXFError

from ..core.sheet_manifest import new_text_output, save_sidecar
from ..core.takeoff_review import (
    QuantityReview,
    ReviewAction,
    load_review,
    reviewed_amounts,
    verified_source_drawings,
)
from .formatters import model_json, spreadsheet_text


def _csv(review: QuantityReview, stream: TextIO) -> None:
    writer = csv.writer(stream, lineterminator="\n", quoting=csv.QUOTE_NONNUMERIC)
    writer.writerow(
        [
            "Row ID",
            "Category",
            "Scope",
            "Unit",
            "Measurement status",
            "Measured before",
            "Measured after",
            "Measured delta",
            "Review status",
            "Reviewed before",
            "Reviewed after",
            "Reviewed delta",
            "Reviewer",
            "Note or RFI",
            "Recorded minutes",
            "Before SHA-256",
            "After SHA-256",
        ]
    )
    latest = review.latest()
    minutes: dict[str, float] = {}
    for entry in review.actions:
        if entry.minutes is not None:
            minutes[entry.row_id] = minutes.get(entry.row_id, 0) + entry.minutes
    for row in review.schedule.rows:
        action = latest.get(row.row_id)
        status = action.decision if action and action.decision != "reopened" else "pending"
        writer.writerow(
            [
                row.row_id,
                row.category.value,
                spreadsheet_text(row.scope),
                spreadsheet_text(row.unit),
                row.status,
                row.before,
                row.after,
                row.delta,
                status,
                *reviewed_amounts(row, action),
                spreadsheet_text(action.reviewer) if action else "",
                spreadsheet_text(action.note) if action else "",
                minutes.get(row.row_id),
                review.schedule.before.sha256,
                review.schedule.after.sha256,
            ]
        )


def _run(args: argparse.Namespace) -> int:
    try:
        review = load_review(args.schedule)
        row = review.find_row(args.row) if args.row is not None else None
        if args.pdf or args.pdf_changes:
            if args.pdf_changes and row is not None:
                raise ValueError("Use --pdf for one row or omit --row for --pdf-changes")
            if args.pdf_changes and not (args.before and args.after):
                raise ValueError("--pdf-changes requires both --before and --after")
            if args.pdf and (row is None or not args.before or not args.after):
                raise ValueError("PDF highlights require --row, --before and --after")
            if any(
                v is not None
                for v in (
                    args.decision,
                    args.correct,
                    args.rfi,
                    args.reviewer,
                    args.minutes,
                    args.note,
                    args.save,
                )
            ):
                raise ValueError("Save decisions in a review before exporting its PDF")
            from ..core.takeoff_highlights import export_highlight_pdf

            output = args.pdf or args.pdf_changes
            export_highlight_pdf(
                review, args.before, args.after, output, row_id=row.row_id if row else None
            )
            print(f"Saved {output}")
            return 0
        if args.csv_file and args.save:
            raise ValueError("Save the JSON review first, then export it with --csv-file")
        if args.verify and not (args.before and args.after):
            raise ValueError("--verify requires both --before and --after")
        if not args.verify and (args.before or args.after):
            raise ValueError("Use --verify or --pdf with the source drawings")
        if args.decision or args.correct is not None or args.rfi is not None:
            if row is None or not args.reviewer:
                raise ValueError("Supply --row and --reviewer when recording a decision")
            if not args.save and not args.json:
                raise ValueError("Use --save or --json to keep the complete review")
            if args.rfi is not None and args.note:
                raise ValueError("Put the full question in --rfi")
            decision = args.decision
            note = args.note or ""
            before = after = None
            if args.correct is not None:
                decision = "corrected"
                before, after = args.correct
            elif args.rfi is not None:
                decision = "rfi"
                note = args.rfi
            review = review.record(
                ReviewAction(
                    row_id=row.row_id,
                    decision=decision,
                    reviewer=args.reviewer,
                    note=note,
                    before=before,
                    after=after,
                    minutes=args.minutes,
                )
            )
        elif args.reviewer is not None or args.note is not None or args.minutes is not None:
            raise ValueError("Reviewer, note and minutes require a decision")
        if args.verify:
            with verified_source_drawings(review, args.before, args.after):
                incomplete = sum(row.status == "review" for row in review.schedule.rows)
                count = len(review.schedule.rows)
                summary = f"all {count} measured rows"
                if incomplete:
                    summary = f"{count} schedule rows, {incomplete} with unavailable quantities"
                print(
                    f"Verified both DXFs and {summary} "
                    f"(measurement version {review.schedule.version}).",
                    file=sys.stderr,
                )
        if args.csv_file:
            with new_text_output(args.csv_file) as stream:
                _csv(review, stream)
            print(f"Saved {args.csv_file}")
            return 0
        if args.save:
            save_sidecar(review, args.save)
    except (ValueError, OSError, DXFError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    if args.csv:
        _csv(review, sys.stdout)
    elif args.json:
        print(model_json(review))
    else:
        latest = review.latest()
        for item in [row] if row else review.schedule.rows:
            action = latest.get(item.row_id)
            status = action.decision if action and action.decision != "reopened" else "pending"
            difference = f"{item.delta:+.2f}" if item.delta is not None else "unavailable"
            print(f"{item.row_id[:12]}  {item.scope}  {difference} {item.unit}  {status}")
            if row and action:
                _, _, amount = reviewed_amounts(item, action)
                if amount is not None:
                    print(f"  Reviewed delta: {amount:+.2f} {item.unit}")
                print(f"  {action.reviewer}: {action.note or action.decision}")
        if args.save:
            print(f"Saved {args.save}")
    return 0


def add_review_takeoff_command(sub) -> None:
    parser = sub.add_parser(
        "review-takeoff", help="Record estimator decisions on a quantity schedule"
    )
    parser.add_argument("schedule", type=Path, help="Original compare-takeoff JSON or saved review")
    parser.add_argument("--row", help="Stable row ID or unique prefix")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--accept", dest="decision", action="store_const", const="accepted")
    actions.add_argument("--correct", nargs=2, type=float, metavar=("BEFORE", "AFTER"))
    actions.add_argument("--rfi", metavar="QUESTION")
    actions.add_argument("--reopen", dest="decision", action="store_const", const="reopened")
    parser.add_argument("--reviewer", help="Reviewer recording this action")
    parser.add_argument("--note", help="Reason for a correction or optional note")
    parser.add_argument("--minutes", type=float, help="Minutes spent on this action")
    parser.add_argument("--save", type=Path, help="Write the complete review to a new JSON file")
    parser.add_argument(
        "--verify", action="store_true", help="Reproduce the full measured schedule from both DXFs"
    )
    parser.add_argument("--before", type=Path, help="Original DXF for verification or highlights")
    parser.add_argument("--after", type=Path, help="Revised DXF for verification or highlights")
    formats = parser.add_mutually_exclusive_group()
    formats.add_argument(
        "--pdf-changes", type=Path, help="Write an indexed PDF of changed and reviewed rows"
    )
    formats.add_argument(
        "--pdf", type=Path, help="Write both source views for one row to a new PDF"
    )
    formats.add_argument("--csv-file", type=Path, help="Publish reviewed rows to a new UTF-8 CSV")
    formats.add_argument("--csv", action="store_true", help="Export measured and reviewed rows")
    formats.add_argument(
        "--json", action="store_true", help="Print the complete review and history"
    )
    parser.set_defaults(handler=_run)
