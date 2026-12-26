"""Review and export an estimator's quantity decisions without a server."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ezdxf.lldxf.const import DXFError

from ..core.sheet_manifest import new_text_output, save_sidecar
from ..core.takeoff_review import (
    QuantityReview,
    ReviewAction,
    load_review,
    reviewed_amounts,
    verified_source_drawings,
)
from .formatters import model_json
from .takeoff_exports import export_review_packet, open_quantity_packet, write_review_csv


def _run(args: argparse.Namespace) -> int:
    try:
        if args.with_manifest and not args.packet:
            raise ValueError("--with-manifest requires --packet")
        if args.require_manifest and args.schedule.suffix.lower() != ".zip":
            raise ValueError("--require-manifest requires an input ZIP")
        if args.schedule.suffix.lower() == ".zip":
            if args.before or args.after:
                raise ValueError("A quantity packet supplies both DXFs; omit --before and --after")
            with open_quantity_packet(args.schedule, require_manifest=args.require_manifest) as (
                review,
                before,
                after,
            ):
                return _review(args, review, before, after, packet=True)
        return _review(args, load_review(args.schedule), args.before, args.after)
    except (ValueError, OSError, DXFError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2


def _review(
    args: argparse.Namespace,
    review: QuantityReview,
    source_before: Path | None,
    source_after: Path | None,
    *,
    packet: bool = False,
) -> int:
    verify = packet or args.verify
    row = review.find_row(args.row) if args.row is not None else None
    if args.pdf or args.pdf_changes or args.packet:
        if (args.pdf_changes or args.packet) and row is not None:
            raise ValueError("Use --pdf for one row or omit --row for a whole-schedule export")
        if not source_before or not source_after:
            if args.pdf:
                raise ValueError("PDF highlights require --row, --before and --after")
            raise ValueError("Whole-schedule exports require both --before and --after")
        if args.pdf and row is None:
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
            raise ValueError("Save decisions in a review before exporting it")
        if args.packet:
            export_review_packet(
                review, source_before, source_after, args.packet, with_manifest=args.with_manifest
            )
            print("Saved verified quantity review packet.")
            return 0
        from ..core.takeoff_highlights import export_highlight_pdf

        output = args.pdf or args.pdf_changes
        export_highlight_pdf(
            review, source_before, source_after, output, row_id=row.row_id if row else None
        )
        print(f"Saved {output}")
        return 0
    if args.csv_file and args.save:
        raise ValueError("Save the JSON review first, then export it with --csv-file")
    if not verify and (source_before or source_after):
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
    if verify:
        if not source_before or not source_after:
            raise ValueError("--verify requires both --before and --after")
        with verified_source_drawings(review, source_before, source_after):
            incomplete = sum(row.status == "review" for row in review.schedule.rows)
            count = len(review.schedule.rows)
            summary = f"all {count} measured rows"
            if incomplete:
                summary = f"{count} schedule rows, {incomplete} with unavailable quantities"
            evidence = "both DXFs, quantities.csv and" if packet else "both DXFs and"
            print(
                f"Verified {evidence} {summary} (measurement version {review.schedule.version}).",
                file=sys.stderr,
            )
    if args.csv_file:
        with new_text_output(args.csv_file) as stream:
            write_review_csv(review, stream)
        print(f"Saved {args.csv_file}")
        return 0
    if args.save:
        save_sidecar(review, args.save)
    if args.csv:
        write_review_csv(review, sys.stdout)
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
    parser.add_argument(
        "schedule",
        type=Path,
        help="Original schedule JSON, saved review JSON, or quantity review ZIP",
    )
    parser.add_argument(
        "--with-manifest", action="store_true", help="Include a v1 file inventory with --packet"
    )
    parser.add_argument(
        "--require-manifest",
        action="store_true",
        help="Reject an input ZIP without a v1 file inventory",
    )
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
        "--packet",
        type=Path,
        help="Bundle verified source DXFs, review, CSV and highlighted PDF in a new ZIP",
    )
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
