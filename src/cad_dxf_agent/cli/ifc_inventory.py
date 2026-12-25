"""Read an IFC4 project without changing the original."""

import sys
from argparse import Namespace

from ..bim.inventory import inventory
from ..core.sheet_manifest import new_text_output


def run_ifc_inventory(args: Namespace) -> int:
    try:
        if args.output and args.output.suffix.lower() != ".json":
            raise ValueError("Choose a new .json destination")
        report = inventory(args.source)
        encoded = report.model_dump_json()
        if args.output:
            with new_text_output(args.output) as stream:
                stream.write(encoded + "\n")
        else:
            sys.stdout.buffer.write(encoded.encode("utf-8") + b"\n")
        return 0
    except (OSError, ValueError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
