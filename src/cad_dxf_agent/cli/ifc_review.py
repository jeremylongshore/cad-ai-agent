"""Resume a solid report or a coordinator's review against both IFC originals."""

import sys
from argparse import Namespace
from pathlib import Path

from .ifc_inventory import publish_ifc


def add_review_command(sub):
    cmd = sub.add_parser("ifc-review", help="Replay IFC4 checks, record decisions or export BCF")
    cmd.add_argument("reference", type=Path)
    cmd.add_argument("moving", type=Path)
    cmd.add_argument("--resume", type=Path, required=True, help="Confirmed check or review JSON")
    cmd.add_argument(
        "--verify-bcf", type=Path, help="Check the issued BCF against the replayed review"
    )
    cmd.add_argument("--pair", help="Full measured violation pair_id")
    cmd.add_argument("--decision", choices=("follow_up", "accept", "reopen"))
    cmd.add_argument("--reviewer")
    cmd.add_argument("--note")
    cmd.add_argument("--output", type=Path, help="New .json review or .bcf / .bcfzip issue file")
    cmd.set_defaults(handler=run_review)


def run_review(args: Namespace) -> int:
    from ..bim.bcf import bcf_members, verify_bcf
    from ..bim.review import Decision, Review, replay
    from .packet import publish_packet

    try:
        decision = None
        if any(v is not None for v in (args.pair, args.decision, args.reviewer, args.note)):
            if not all((args.pair, args.decision, args.reviewer, args.note)):
                raise ValueError("Supply --pair, --decision, --reviewer and --note together")
            decision = Decision(
                pair_id=args.pair, action=args.decision, reviewer=args.reviewer, note=args.note
            )
        if args.output and args.output.suffix.lower() in {".bcf", ".bcfzip"}:
            if args.verify_bcf:
                raise ValueError("Choose BCF verification or BCF export, not both")
            if decision:
                raise ValueError("Save decisions as review JSON before exporting BCF")
            review = replay(args.reference, args.moving, args.resume)
            publish_packet(args.output, bcf_members(review.report), directories=True)
            return 0

        def checked_review() -> Review:
            result = replay(args.reference, args.moving, args.resume, decision)
            if args.verify_bcf:
                verify_bcf(args.verify_bcf, result.report)
            return result

        return publish_ifc(args.output, checked_review)
    except (ValueError, OSError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
