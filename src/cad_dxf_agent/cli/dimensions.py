"""Inventory dimension sources and replay a saved preview without changing a DXF."""

import sys
from pathlib import Path

import ezdxf
from ezdxf.lldxf.const import DXFError

from ..core.dimension_delivery import replay_delivery
from ..core.dimensions import inspect_dimensions
from ..core.pdf_measure import read_evidence_json
from ..core.plan_converter import drawing_digest
from ..core.review import MAX_SOURCE, check_files, same_review
from ..core.sheet_manifest import save_sidecar
from ..models.dimensions import ReviewerMapping
from .formatters import dimension_change, model_json


def run_dimensions(args):
    try:
        check_files(args.source, args.issued, limit=MAX_SOURCE)
        check_files(args.mapping, args.verify)
        if args.issued:
            if args.delete or args.mapping:
                raise ValueError(
                    "An issued copy requires native links without mappings or deletions."
                )
            saved = read_evidence_json(args.verify) if args.verify else None
            if args.verify and not isinstance(saved, dict):
                raise ValueError("Choose a dimension receipt JSON object.")
            delivery = replay_delivery(args.source, args.issued, args.edit, saved)
            if args.output:
                save_sidecar(delivery, args.output)
            if args.json:
                print(model_json(delivery))
            else:
                print(f"Verified {len(delivery.dimension_updates)} regenerated dimensions")
                for update in delivery.dimension_updates:
                    print(f"{update.layout} · {update.handle} · {dimension_change(update)}")
            return 0
        digest = drawing_digest(args.source)
        doc = ezdxf.readfile(args.source)
        if digest != drawing_digest(args.source):
            raise ValueError("Drawing changed during review.")
        for handle in args.edit + args.delete:
            if doc.entitydb.get(handle.upper()) is None:
                raise ValueError(f"Unknown handle {handle}.")
        mapping = (
            ReviewerMapping.model_validate(read_evidence_json(args.mapping))
            if args.mapping
            else None
        )
        report = inspect_dimensions(
            doc, digest, edited=args.edit, deleted=args.delete, mapping=mapping
        )
        if args.verify and not same_review(
            read_evidence_json(args.verify), report.model_dump(mode="json")
        ):
            raise ValueError("Saved dimension review differs from this drawing or edit.")
        if args.output:
            save_sidecar(report, args.output)
    except (ValueError, OSError, DXFError, RecursionError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(model_json(report))
    else:
        prefix = "Verified " if args.verify else ""
        print(f"{prefix}{len(report.dimensions)} dimensions · {report.units} · read-only")
        for row in report.dimensions:
            sources = ", ".join(row.sources) or "none"
            print(
                f"{row.layout} · {row.handle} {row.kind} · {row.relation}"
                f" · {row.impact} · sources {sources}"
            )
            for issue in row.review:
                print(f"  {issue}")
        for handle in report.unassigned_associations:
            print(f"Review unassigned DIMASSOC {handle}")
    return 0


def add_dimensions_command(sub):
    parser = sub.add_parser("dimensions", help="Review native DXF dimension dependencies")
    parser.add_argument("source", type=Path)
    parser.add_argument(
        "--edit", action="append", default=[], help="Proposed transform handle (repeatable)"
    )
    parser.add_argument(
        "--delete", action="append", default=[], help="Proposed deletion handle (repeatable)"
    )
    parser.add_argument("--issued", type=Path, help="Replay a regenerated DXF against the original")
    parser.add_argument("--mapping", type=Path, help="Explicit source-bound endpoint choices")
    parser.add_argument("--verify", type=Path, help="Check saved review or issued receipt")
    parser.add_argument("--output", type=Path, help="New review JSON file")
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(handler=run_dimensions)
