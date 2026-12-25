"""Inventory dimension sources and replay a saved preview without changing a DXF."""

import sys
from pathlib import Path

import ezdxf
from ezdxf.lldxf.const import DXFError

from ..core.dimensions import inspect_dimensions
from ..core.pdf_measure import read_evidence_json
from ..core.plan_converter import drawing_digest
from ..core.review import MAX_SOURCE, check_files
from ..core.sheet_manifest import save_sidecar
from ..models.dimensions import ReviewerMapping
from .formatters import model_json


def _same_review(saved, actual):
    # Browsers encode whole floats as integers. Keep booleans distinct from numbers.
    if isinstance(actual, dict):
        return (
            isinstance(saved, dict)
            and saved.keys() == actual.keys()
            and all(_same_review(saved[k], v) for k, v in actual.items())
        )
    if isinstance(actual, list):
        return (
            isinstance(saved, list)
            and len(saved) == len(actual)
            and all(_same_review(a, b) for a, b in zip(saved, actual, strict=True))
        )
    return isinstance(saved, bool) == isinstance(actual, bool) and saved == actual


def run_dimensions(args):
    try:
        check_files(args.source, limit=MAX_SOURCE)
        check_files(args.mapping, args.verify)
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
        if args.verify and not _same_review(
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
    parser.add_argument("--mapping", type=Path, help="Explicit source-bound endpoint choices")
    parser.add_argument(
        "--verify", type=Path, help="Check saved review against this DXF and selection"
    )
    parser.add_argument("--output", type=Path, help="New review JSON file")
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(handler=run_dimensions)
