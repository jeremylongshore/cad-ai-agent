"""Inspect and reproduce selected native DXF measurements."""

import sys
from pathlib import Path

from ..core.dxf_measure import MeasureRequest, measure_dxf
from ..core.sheet_manifest import save_sidecar


def run_measure(args):
    try:
        if args.packet:
            from .engineering_packet import export_packet

            export_packet(args.packet, args.source, args.selection, args.rules, verify=args.verify)
            return 0
        report = measure_dxf(
            MeasureRequest(
                source=args.source, selection=args.selection, rules=args.rules, verify=args.verify
            )
        )
        if args.output:
            save_sidecar(report, args.output)
        print(report.model_dump_json(indent=2))
    except (ValueError, OSError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    return 0


def add_measure_dxf_command(sub):
    parser = sub.add_parser(
        "measure-dxf", help="Measure DXF spans, paths, exit routes and area ratios"
    )
    parser.add_argument("source", type=Path, help="Original DXF drawing")
    parser.add_argument("--selection", required=True, type=Path, help="Model-space selection JSON")
    parser.add_argument("--rules", type=Path, help="Reviewed project rules for this trace")
    parser.add_argument("--verify", type=Path, help="Reproduce a saved result from all inputs")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--packet", type=Path, help="Save a project review ZIP with --rules")
    output.add_argument("--output", type=Path, help="New measurement JSON file")
    parser.set_defaults(handler=run_measure)
