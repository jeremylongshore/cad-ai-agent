"""cad-analyze — headless deterministic drawing analysis CLI.

Runs the no-LLM analysis capabilities against a DXF and prints a human-readable
report or, with ``--json``, the structured report model. None of these
capabilities call an LLM or require an API key — they are pure deterministic
extractors, which makes this CLI the stable contract the Claude Code skill drives.

Subcommands:
  compliance  built-in ADA/IBC/residential rule screening
  measure-dxf  selected model-space spans, routes and area ratios
  health      drawing quality / health report
  takeoff     automated quantity takeoff
  compare-takeoff  signed changes in model-space quantities
  price-takeoff  priced changes from reviewed quantities and a dated price book
  summary     plain-English drawing summary
  rfi         RFIs generated from detected ambiguities
  manifest    inventory DXF layouts and PDF pages
  match-sheets  pair layouts or pages across revisions
  zones       closed-loop room/zone detection
"""

from __future__ import annotations

import argparse
import csv
import sys
from argparse import Namespace
from pathlib import Path

from ezdxf.lldxf.const import DXFStructureError

from .. import __version__
from ..core.compliance_rules import BUILTIN_PROFILES, check_compliance
from ..core.drawing_summarizer import summarize_drawing
from ..core.dxf_reader import load_dxf
from ..core.health_checker import check_drawing_health
from ..core.rfi_generator import generate_rfi
from ..core.takeoff_engine import TAKEOFF_UNITS, generate_takeoff
from ..core.zone_detector import detect_zones
from .formatters import model_json, spreadsheet_text


def _load_context(path: str):
    """Load a DXF into a DrawingContext, or exit(2) with a clear message."""
    p = Path(path)
    if not p.exists():
        print(f"cad-analyze: file not found: {path}", file=sys.stderr)
        raise SystemExit(2)
    try:
        return load_dxf(p)
    except (OSError, DXFStructureError) as exc:
        print(f"cad-analyze: unable to read DXF {path}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def _emit(report, *, title: str, as_json: bool) -> None:
    """Print the report as indented JSON (--json) or a readable text summary."""
    if as_json:
        print(model_json(report))
        return
    data = report.model_dump()
    print(f"# {title}")
    for key, value in data.items():
        if isinstance(value, list):
            print(f"{key} ({len(value)}):")
            for item in value[:25]:
                print(f"  - {item}")
        elif isinstance(value, dict):
            print(f"{key}: {{{len(value)} keys}}")
        else:
            print(f"{key}: {value}")


def cmd_compliance(args: Namespace) -> int:
    ctx = _load_context(args.dxf)
    report = check_compliance(ctx, profile=args.profile)
    _emit(report, title=f"Compliance ({args.profile})", as_json=args.json)
    # Non-zero exit when violations are present, so callers/CI can gate on it.
    if report.violation_count:
        return 1
    return 2 if report.review_reason else 0


def cmd_health(args: Namespace) -> int:
    ctx = _load_context(args.dxf)
    report = check_drawing_health(ctx)
    _emit(report, title="Drawing Health", as_json=args.json)
    return 0


def cmd_takeoff(args: Namespace) -> int:
    ctx = _load_context(args.dxf)
    try:
        report = generate_takeoff(ctx, unit=args.unit, join_mm=args.join_mm)
    except ValueError as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    if not args.json:
        for warning in report.warnings:
            print(warning, file=sys.stderr)
    if args.csv:
        writer = csv.writer(sys.stdout, lineterminator="\n", quoting=csv.QUOTE_ALL)
        for row in report.to_csv_rows():
            # Drawing-supplied names must remain literal cells in spreadsheet applications.
            writer.writerow([spreadsheet_text(cell) for cell in row])
    else:
        _emit(report, title="Quantity Takeoff", as_json=args.json)
    return 0


def cmd_summary(args: Namespace) -> int:
    ctx = _load_context(args.dxf)
    zones = detect_zones(ctx)
    report = summarize_drawing(ctx, zones=zones)
    _emit(report, title="Drawing Summary", as_json=args.json)
    return 0


def cmd_rfi(args: Namespace) -> int:
    ctx = _load_context(args.dxf)
    zones = detect_zones(ctx)
    report = generate_rfi(ctx, zones=zones)
    _emit(report, title="RFI", as_json=args.json)
    return 0


def cmd_zones(args: Namespace) -> int:
    ctx = _load_context(args.dxf)
    try:
        report = detect_zones(ctx, tolerance=args.tolerance, layout=args.layout)
    except ValueError as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    if not args.json:
        for warning in report.warnings:
            print(warning, file=sys.stderr)
    _emit(report, title="Zone Detection", as_json=args.json)
    return 0


def cmd_pdf_markups(args: Namespace) -> int:
    from ..core.pdf_markups import read_page_markups

    try:
        report = read_page_markups(args.source, args.page)
    except (OSError, ValueError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    print(model_json(report))
    return 0


def cmd_manifest(args: Namespace) -> int:
    from ..core.sheet_manifest import build_manifest, save_manifest

    try:
        report = build_manifest(args.source, args.revision, label_files=tuple(args.label))
        if args.output:
            save_manifest(report, args.output)
    except (ValueError, OSError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(model_json(report))
    else:
        print(f"{report.filename}  SHA-256 {report.source_sha256}")
        for sheet in report.sheets:
            name = f"Page {sheet.page_number}" if sheet.kind == "pdf" else sheet.layout_name
            print(f"{name}  sheet {sheet.sheet_number or '?'}  revision {sheet.revision or '?'}")
            if sheet.sheet_title:
                print(f"  Title: {sheet.sheet_title}")
            if sheet.review:
                print(f"  Review: {', '.join(sheet.review)}")
    return 0


def cmd_inspect_import(args: Namespace) -> int:
    import json
    from tempfile import TemporaryDirectory

    from ..core.converter import convert_to_dxf

    try:
        with TemporaryDirectory() as output:
            result = convert_to_dxf(args.source, output_dir=output)
    except (OSError, ValueError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    pages = [page.report() for page in result.classifications or []]
    report = {
        "source": result.source_path.name,
        "format": result.source_format,
        "success": result.success,
        "backend": result.backend,
        "backend_available": result.backend_available,
        "warnings": result.warnings,
        "error": result.error,
        "pages": pages,
    }
    if result.pdf_import_scope:
        report["pdf_import_scope"] = result.pdf_import_scope
    if result.source_format == "dwg":
        report["fidelity"] = "unverified" if result.success else "not_assessed"
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{report['source']} — {result.backend or result.source_format}")
        for warning in result.warnings:
            print(warning)
        if result.error:
            print(result.error, file=sys.stderr)
        elif result.source_format == "dwg":
            print("DWG conversion succeeded. Fidelity requires comparison with the source drawing.")
    return 0 if result.success else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cad-analyze",
        description="Local drawing analysis for DXF and PDF — no LLM or API key required.",
    )
    parser.add_argument("--version", action="version", version=f"cad-analyze {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def _add(name: str, handler, help_text: str) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, help=help_text)
        sp.add_argument("dxf", help="Path to the DXF file to analyze")
        formats = sp.add_mutually_exclusive_group()
        formats.add_argument(
            "--json", action="store_true", help="Emit the structured report as JSON"
        )
        if name == "takeoff":
            formats.add_argument(
                "--csv", action="store_true", help="Write spreadsheet CSV to stdout"
            )
        sp.set_defaults(handler=handler)
        return sp

    _add("health", cmd_health, "Drawing quality / health report")
    takeoff = _add("takeoff", cmd_takeoff, "Automated quantity takeoff")
    takeoff.add_argument(
        "--unit",
        choices=TAKEOFF_UNITS,
        help="Convert model-space quantities using DXF $INSUNITS (default: native, all layouts)",
    )
    takeoff.add_argument(
        "--join-mm",
        type=float,
        help="Room join in mm (default: 0.5 mm with --unit, 0.5 native units otherwise)",
    )
    _add("summary", cmd_summary, "Plain-English drawing summary")
    _add("rfi", cmd_rfi, "Generate RFIs from detected ambiguities")

    p_comp = _add("compliance", cmd_compliance, "Built-in ADA/IBC/residential screening")
    p_comp.add_argument(
        "--profile",
        default="ada",
        choices=sorted(BUILTIN_PROFILES),
        help="Compliance profile (default: ada; e.g. ibc-2021, residential)",
    )

    p_zones = _add("zones", cmd_zones, "Closed-loop room/zone detection with area calc")
    p_zones.add_argument("--layout", help="Inspect one model or paper layout by name")
    p_zones.add_argument(
        "--tolerance", type=float, default=0.5, help="Loop-closing tolerance (default: 0.5)"
    )

    inspect_import = sub.add_parser("inspect-import", help="Check what survives drawing conversion")
    inspect_import.add_argument("source", type=Path)
    inspect_import.add_argument("--json", action="store_true")
    inspect_import.set_defaults(handler=cmd_inspect_import)

    manifest = sub.add_parser("manifest", help="Inventory DXF layouts or PDF pages")
    manifest.add_argument("source", type=Path)
    manifest.add_argument("--revision", help="Revision label supplied by the reviewer")
    manifest.add_argument("--output", type=Path, help="Write a new JSON sidecar")
    manifest.add_argument("--json", action="store_true", help="Print the full JSON manifest")
    manifest.add_argument(
        "--label",
        type=Path,
        action="append",
        default=[],
        help="Include a reviewed PDF sheet label (repeatable)",
    )
    manifest.set_defaults(handler=cmd_manifest)

    from .backup_library import run_backup_library
    from .compare_takeoff import add_compare_takeoff_command
    from .dimensions import add_dimensions_command
    from .dxf_measure import add_measure_dxf_command
    from .engineering_packet import add_engineering_review
    from .example import run_example
    from .ifc_example import run_ifc_example
    from .ifc_federation import add_federation_command
    from .ifc_inventory import run_ifc_inventory
    from .ifc_review import add_review_command
    from .match_sheets import add_match_sheets_command
    from .pdf_measure import add_pdf_measure_commands
    from .price_takeoff import add_price_takeoff_command
    from .review_redline import add_redline_command
    from .review_takeoff import add_review_takeoff_command
    from .revision_table import add_revision_table_command
    from .sheet_label import add_sheet_label_command
    from .xrefs import add_xrefs_command

    backup = sub.add_parser(
        "backup-library", help="Back up the running local SQLite drawing library"
    )
    backup.add_argument(
        "--library-dir", type=Path, help="Library directory (default CAD_LOCAL_LIBRARY_DIR)"
    )
    backup.add_argument("--output", required=True, help="New .tgz archive path, or - for stdout")
    backup.set_defaults(handler=run_backup_library)

    example = sub.add_parser("example", help="Try the included office DXFs or slab PDF")
    exports = example.add_mutually_exclusive_group()
    exports.add_argument(
        "--output", type=Path, help="Save both drawings and the report as a new ZIP"
    )
    exports.add_argument(
        "--pdf-addendum",
        type=Path,
        help="Save the revised slab plan and drawing index as a new PDF",
    )
    exports.add_argument("--pdf-sheet", type=Path, help="Save the dimensioned slab as a new PDF")
    example.set_defaults(handler=run_example)

    ifc = sub.add_parser("ifc-example", help="Verify the bundled IFC4 beam and duct (BIM extra)")
    ifc.add_argument(
        "--output", type=Path, help="Save all three models and verified JSON in a new ZIP"
    )
    ifc.set_defaults(handler=run_ifc_example)

    inventory = sub.add_parser(
        "ifc-inventory", help="List IFC4 elements, properties and local placements (BIM extra)"
    )
    inventory.add_argument("source", type=Path, help="IFC4 STEP file up to 32 MiB")
    inventory.add_argument("--output", type=Path, help="Write a new JSON file instead of stdout")
    inventory.set_defaults(handler=run_ifc_inventory)
    add_federation_command(sub)
    add_review_command(sub)

    markups = sub.add_parser("pdf-markups", help="Read native PDF review comments as JSON")
    markups.add_argument("source", type=Path)
    markups.add_argument("--page", type=int, required=True)
    markups.set_defaults(handler=cmd_pdf_markups)

    add_compare_takeoff_command(sub)
    add_match_sheets_command(sub)
    add_pdf_measure_commands(sub)
    add_redline_command(sub)
    add_review_takeoff_command(sub)
    add_price_takeoff_command(sub)
    add_revision_table_command(sub)
    add_sheet_label_command(sub)
    add_dimensions_command(sub)
    add_measure_dxf_command(sub)
    add_engineering_review(sub)
    add_xrefs_command(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point for the ``cad-analyze`` console script."""
    args = build_parser().parse_args(argv)
    return int(args.handler(args))


if __name__ == "__main__":
    raise SystemExit(main())
