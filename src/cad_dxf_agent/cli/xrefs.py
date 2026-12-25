"""Check a relocated drawing set without changing any of its drawings."""

import json
import sys
from argparse import Namespace
from pathlib import Path

from ..core.pdf_measure import read_evidence_json
from ..core.review import check_files
from ..core.sheet_manifest import save_sidecar
from ..core.xref_geometry import GeometryRequest, review_geometry
from ..core.xref_graph import XrefRequest, package_xrefs, resolve_xrefs
from ..models.xref_geometry import GeometryReport
from .formatters import model_json


def _describe_paths(report: GeometryReport) -> None:
    for title, scene in (("Original", report.original), ("Revision", report.revision)):
        if not scene:
            continue
        print(f"{title} — {scene.links.host} · {scene.links.unresolved} unresolved")
        for layout in scene.layouts:
            coverage = "measured" if layout.complete else "INCOMPLETE subtotal"
            print(f"  {layout.layout} · {coverage} {layout.measured_length:.10g} {layout.unit}")
            for i, path in enumerate(layout.paths):
                chain = "/".join(
                    f"{cell.handle}[{cell.row},{cell.column}]" for cell in path.source.instance_path
                )
                quantity = f"{path.length:.10g}" if path.length is not None else "unmeasured"
                print(
                    f"    #{i} {path.owner} {chain} / {path.source.handle} "
                    f"{path.layer} {path.entity} {quantity}"
                )
    for source in report.changed_sources:
        print(f"Changed source: {source}")
    for change in report.changes:
        delta = f"{change.length_delta:+.10g}" if change.length_delta is not None else "withheld"
        print(f"{change.layout} · length change {delta}")
        for item in change.paths:
            print(f"  {item.status} · {item.before} → {item.after}")


def run_xrefs(args: Namespace) -> int:
    try:
        original = XrefRequest(
            host=args.host,
            root=args.root,
            archive=args.archive,
            remaps=args.remap,
            unloaded=args.unload,
        )
        revision = None
        if args.compare_archive or args.compare_root:
            revision = XrefRequest(
                host=args.host,
                archive=args.compare_archive,
                root=args.compare_root,
                remaps=args.remap,
                unloaded=args.unload,
            )
        report = (
            review_geometry(GeometryRequest(original=original, revision=revision))
            if args.geometry or revision
            else resolve_xrefs(original)
        )
        if args.verify:
            check_files(args.verify)
            # Saved paths and decisions are evidence only. Never follow them on replay.
            previous = read_evidence_json(args.verify)
            if json.dumps(previous, sort_keys=True) != json.dumps(
                report.model_dump(mode="json"), sort_keys=True
            ):
                raise ValueError("Saved reference report differs from this drawing set or review.")
        if args.package:
            if revision or args.output:
                raise ValueError("Package one reviewed set at a time, separately from --output.")
            links = report.original.links if isinstance(report, GeometryReport) else report
            package_xrefs(original, links, args.package)
        if args.output:
            save_sidecar(report, args.output)
    except (ValueError, OSError, RecursionError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(model_json(report))
    elif isinstance(report, GeometryReport):
        _describe_paths(report)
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
    if isinstance(report, GeometryReport):
        return 0 if report.complete else 1
    return 1 if report.unresolved else 0


def add_xrefs_command(sub) -> None:
    parser = sub.add_parser(
        "xrefs", help="Check nested DXF references in a project directory or ZIP"
    )
    parser.add_argument(
        "host", nargs="?", default="", help="Host DXF path relative to the supplied root or ZIP"
    )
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
    parser.add_argument(
        "--geometry",
        action="store_true",
        help="Review placed paths and measured lengths per layout",
    )
    comparison = parser.add_mutually_exclusive_group()
    comparison.add_argument(
        "--compare-root", type=Path, help="Compare geometry with a revised project directory"
    )
    comparison.add_argument(
        "--compare-archive",
        type=Path,
        help="Compare geometry with a revised ZIP at the same host path",
    )
    parser.add_argument(
        "--package", type=Path, help="Publish a new verified ZIP with reachable DXFs and a manifest"
    )
    parser.add_argument("--output", type=Path, help="Save a new JSON reference report")
    parser.add_argument(
        "--verify", type=Path, help="Reproduce a report from the supplied originals"
    )
    parser.add_argument("--json", action="store_true", help="Print the full report")
    parser.set_defaults(handler=run_xrefs)
