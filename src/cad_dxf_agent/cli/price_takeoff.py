"""Price verified DXF review JSON or an unopened quantity packet offline."""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import ExitStack
from datetime import date
from decimal import DecimalException
from pathlib import Path

from ezdxf.lldxf.const import DXFError

from ..core.price_book import PriceBook, PriceMap, read_json
from ..core.priced_takeoff import PricingPolicy, price_takeoff
from ..core.sheet_manifest import save_sidecar
from ..core.takeoff_review import load_review, verified_source_drawings
from .estimate_office import publish_office
from .formatters import model_json
from .takeoff_exports import open_quantity_packet


def _run(args: argparse.Namespace) -> int:
    try:
        if args.verify and (args.template or args.output):
            raise ValueError("Verify the original estimate before creating a new JSON file")
        if args.template and any(
            v is not None
            for v in (args.book, args.mapping, args.as_of, args.waste_percent, args.markup_percent)
        ):
            raise ValueError("Omit prices and pricing policy when creating a blank mapping")
        if not args.template and not (args.book and args.mapping and args.as_of):
            raise ValueError("Supply --book, --mapping and --as-of, or choose --template")
        with ExitStack() as stack:
            if args.review.suffix.lower() == ".zip":
                if args.before or args.after:
                    raise ValueError("A quantity packet already supplies both DXFs")
                review, first, second = stack.enter_context(
                    open_quantity_packet(args.review, require_manifest=args.require_manifest)
                )
            else:
                if args.require_manifest:
                    raise ValueError("--require-manifest requires a quantity ZIP")
                if not args.before or not args.after:
                    raise ValueError("Supply --before and --after for a JSON schedule or review")
                first, second = args.before, args.after
                review = load_review(args.review)
            sources = stack.enter_context(verified_source_drawings(review, first, second))
            if args.template:
                save_sidecar(PriceMap.template(review), args.template)
                return 0
            day = date.fromisoformat(args.as_of)
            if day.isoformat() != args.as_of:
                raise ValueError("Use YYYY-MM-DD for --as-of")
            book = PriceBook.model_validate_json(read_json(args.book))
            mapping = PriceMap.model_validate_json(read_json(args.mapping))
            policy = PricingPolicy(
                as_of=day,
                waste_percent=args.waste_percent if args.waste_percent is not None else "0",
                markup_percent=args.markup_percent if args.markup_percent is not None else "0",
            )
            estimate = price_takeoff(review, book, mapping, policy)
            if args.verify:
                # Compare every field, including reviewer history, rate sources and nulls.
                actual = json.dumps(
                    json.loads(read_json(args.verify)), sort_keys=True, allow_nan=False
                )
                expected = json.dumps(
                    estimate.model_dump(mode="json"), sort_keys=True, allow_nan=False
                )
                if actual != expected:
                    raise ValueError(
                        "Estimate differs from the reproduced quantities, rates or policy"
                    )
                print(f"Verified {estimate.status} estimate.")
            if args.workbook:
                from .estimate_workbook import render_workbook

                publish_office(estimate, args.workbook, ".xlsx", render_workbook)
            elif args.memo:
                from .estimate_memo import render_memo

                publish_office(estimate, args.memo, ".docx", render_memo)
            elif args.packet:
                from .estimate_packet import digest, export_estimate

                export_estimate(estimate, *sources, args.packet)
                print(f"Estimate ZIP SHA-256 {digest(args.packet)}")
            elif args.output:
                save_sidecar(estimate, args.output)
            elif not args.verify:
                print(model_json(estimate))
            if estimate.total is None:
                count = estimate.unpriced_rows
                warnings = len(estimate.coverage_warnings)
                print(
                    "Incomplete estimate. Total withheld. "
                    f"{count} unpriced row{'s' if count != 1 else ''}, "
                    f"{warnings} coverage warning{'s' if warnings != 1 else ''}.",
                    file=sys.stderr,
                )
            elif args.output or args.verify or args.workbook or args.memo or args.packet:
                totals = estimate.total
                print(
                    f"{estimate.currency} baseline {totals.baseline:.2f}, "
                    f"revised {totals.revised:.2f}, change {totals.delta:+.2f}",
                    file=sys.stderr,
                )
        return 0
    except (ValueError, OSError, DXFError, DecimalException, RecursionError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2


def add_price_takeoff_command(sub) -> None:
    parser = sub.add_parser("price-takeoff", help="Map local unit rates to reviewed DXF quantities")
    parser.add_argument("review", type=Path, help="Quantity review ZIP or JSON with both DXFs")
    parser.add_argument("--before", type=Path)
    parser.add_argument("--after", type=Path)
    parser.add_argument(
        "--require-manifest", action="store_true", help="Require a manifest in a quantity ZIP"
    )
    parser.add_argument("--book", type=Path, help="Version 1 local price book JSON")
    parser.add_argument("--mapping", type=Path, help="Estimator-completed mapping JSON")
    parser.add_argument("--as-of", metavar="YYYY-MM-DD", help="Select rates for this date")
    parser.add_argument("--waste-percent", help="Cost allowance on the base extension (default 0)")
    parser.add_argument("--markup-percent", help="Markup on base plus waste allowance (default 0)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--template", type=Path, help="Save a blank schedule-specific price map")
    mode.add_argument("--output", type=Path, help="Save a new JSON estimate")
    mode.add_argument("--workbook", type=Path, help="Save a new XLSX cost workbook")
    mode.add_argument("--packet", type=Path, help="Save a complete estimate review ZIP")
    mode.add_argument("--memo", type=Path, help="Save an editable DOCX review draft")
    parser.add_argument(
        "--verify", type=Path, help="Reproduce a delivered estimate with these inputs"
    )
    parser.set_defaults(handler=_run)

    receipt = sub.add_parser("review-estimate", help="Check a priced DXF handoff offline")
    receipt.add_argument("delivery", type=Path)
    receipt.add_argument("--sha256", required=True, help="Trusted ZIP digest from the sender")
    receipt.add_argument("--book", type=Path, help="Independent original price book")
    receipt.add_argument("--mapping", type=Path, help="Original price map for this schedule")
    receipt.add_argument("--reissue", type=Path, help="Reproduce all documents before copying")
    receipt.set_defaults(handler=_receipt)


def _receipt(args: argparse.Namespace) -> int:
    from .estimate_packet import review_estimate

    try:
        estimate = review_estimate(
            args.delivery, args.sha256, args.book, args.mapping, args.reissue
        )
    except (ValueError, OSError, DXFError, DecimalException, RecursionError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    basis = "original book and mapping" if args.book else "selected quotes only"
    print(f"Verified {estimate.status} estimate using {basis}.")
    if estimate.total:
        print(f"{estimate.currency} change {estimate.total.delta:+.2f}")
    else:
        print(f"Total withheld. {estimate.unpriced_rows} unpriced.")
    return 0
