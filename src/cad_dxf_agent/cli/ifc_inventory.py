"""Read an IFC4 project without changing the original."""

import sys
from argparse import Namespace
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel

from ..bim.inventory import inventory
from ..core.sheet_manifest import new_text_output


def run_ifc_inventory(args: Namespace) -> int:
    return publish_ifc(args.output, lambda: inventory(args.source))


def publish_ifc(output: Path | None, read: Callable[[], BaseModel]) -> int:
    try:
        if output and output.suffix.lower() != ".json":
            raise ValueError("Choose a new .json destination")
        report = read()
        encoded = report.model_dump_json()
        if output:
            with new_text_output(output) as stream:
                stream.write(encoded + "\n")
        else:
            sys.stdout.buffer.write(encoded.encode("utf-8") + b"\n")
        return 0
    except (OSError, ValueError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
