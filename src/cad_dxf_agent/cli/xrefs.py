"""Check a relocated drawing set without changing any of its drawings."""

import json
import sys
from argparse import Namespace
from pathlib import Path

from ..core.pdf_measure import read_evidence_json
from ..core.review import check_files
from ..core.sheet_manifest import save_sidecar
from ..core.xref_graph import XrefRequest, resolve_xrefs
from .formatters import model_json


def run_xrefs(args: Namespace) -> int:
    try:
        report = resolve_xrefs(
            XrefRequest(
                host=args.host,
                root=args.root,
                archive=args.archive,
                remaps=args.remap,
                unloaded=args.unload,
            )
        )
        if args.verify:
            check_files(args.verify)
            # Saved paths and decisions are evidence only. Never follow them on replay.
            previous = read_evidence_json(args.verify)
            if json.dumps(previous, sort_keys=True) != json.dumps(
                report.model_dump(mode="json"), sort_keys=True
            ):
                raise ValueError("Saved reference report differs from this drawing set or review.")
        if args.output:
            save_sidecar(report, args.output)
    except (ValueError, OSError, RecursionError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(model_json(report))
    else:
        prefix = "Verified " if args.verify else ""
        print(
            f"{prefix}{report.host} — reference coverage {report.coverage}. "
            f"{report.resolved} resolved, {report.excluded_overlays} nested overlays excluded, "
            f"{report.unresolved} unresolved."
        )
        for ref in report.references:
            where = " → ".join(ref.cycle) or ref.target or ref.recorded_path or ref.block
            print(
                f"  {ref.parent} [{ref.source.handle}] {ref.kind} {where} "
                f"({ref.status.replace('_', ' ')})"
            )
        if report.unresolved:
            print("Quantities are incomplete on " + ", ".join(report.quantity_gaps))
    return 1 if report.unresolved else 0


def add_xrefs_command(sub) -> None:
    parser = sub.add_parser(
        "xrefs", help="Check nested DXF references in a project directory or ZIP"
    )
    parser.add_argument("host", help="Host DXF path relative to the supplied root or ZIP")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--root", type=Path, help="Only look for drawings inside this directory")
    group.add_argument("--archive", type=Path, help="Read the drawing set from this ZIP")
    parser.add_argument(
        "--remap",
        nargs=2,
        action="append",
        default=[],
        metavar=("RECORDED", "TARGET"),
        help="Map an exact recorded reference to a project-relative DXF",
    )
    parser.add_argument(
        "--unload",
        nargs=2,
        action="append",
        default=[],
        metavar=("PARENT", "BLOCK"),
        help="Mark a named link in a parent drawing as unloaded",
    )
    parser.add_argument("--output", type=Path, help="Save a new JSON reference report")
    parser.add_argument(
        "--verify", type=Path, help="Reproduce a report from the supplied originals"
    )
    parser.add_argument("--json", action="store_true", help="Print the full report")
    parser.set_defaults(handler=run_xrefs)
