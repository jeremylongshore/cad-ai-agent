"""Run a fixed IFC4 comparison without loading native IFC libraries into the CLI."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from argparse import Namespace
from importlib.util import find_spec
from pathlib import Path

from ..bim import probe
from .packet import publish_packet


def example_report() -> tuple[bytes, dict[str, bytes]]:
    if find_spec("ifcopenshell") is None:
        raise ValueError("Install the optional BIM backend with pip install 'cad-dxf-agent[bim]'")
    worker = Path(probe.__file__)
    sources = {name: (worker.parent / "examples" / name).read_bytes() for name in probe.SAMPLES}
    try:
        result = subprocess.run(  # noqa: S603 - fixed interpreter and bundled worker, no user argv
            [sys.executable, "-I", str(worker)],
            env={**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"},
            capture_output=True,
            timeout=60,
            check=True,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("IFC example exceeded 60 seconds") from None
    except subprocess.CalledProcessError as exc:
        raise ValueError(
            f"IFC verification failed (worker exit {exc.returncode}). "
            "Check the installed BIM backend and example files."
        ) from None
    try:
        report = json.loads(result.stdout)
        probe.verify(report["beam_vs_duct"], report["beam_vs_raised_duct"])
        for name, data in sources.items():
            if report["sources"][name]["sha256"] != hashlib.sha256(data).hexdigest():
                raise ValueError("IFC example source changed during verification")
    except (KeyError, IndexError, TypeError, json.JSONDecodeError):
        raise ValueError("Invalid IFC worker report") from None
    return result.stdout, sources


def run_ifc_example(args: Namespace) -> int:
    try:
        if args.output and args.output.suffix.lower() != ".zip":
            raise ValueError("Choose a new .zip destination")
        report, sources = example_report()
        if args.output:
            publish_packet(args.output, {**sources, "report.json": report})
        print(report.decode("utf-8").strip())
        return 0
    except (OSError, ValueError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
