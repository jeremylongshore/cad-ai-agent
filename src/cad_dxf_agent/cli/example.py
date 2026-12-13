"""Work with the example drawings supplied in the package."""

from __future__ import annotations

import argparse
import os
import sys
from importlib.metadata import distribution
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from ezdxf.lldxf.const import DXFError

from .. import __version__
from ..core.takeoff_comparison import compare_takeoff


def run_example(args: argparse.Namespace) -> int:
    output: Path | None = args.output
    examples = files("cad_dxf_agent").joinpath("examples")
    try:
        if args.pdf_sheet or args.pdf_addendum:
            destination = args.pdf_sheet or args.pdf_addendum
            filename = "addendum.pdf" if args.pdf_addendum else "slab.pdf"
            if destination.suffix.lower() != ".pdf":
                raise ValueError("Choose a .pdf destination for the example sheet")
            with TemporaryDirectory(dir=destination.parent) as staging:
                staged = Path(staging) / "slab.pdf"
                staged.write_bytes(examples.joinpath("slab", filename).read_bytes())
                os.link(staged, destination)
            print(f"Saved {destination}. Calibrate the slab using the printed 40 ft dimension.")
            return 0
        office = examples.joinpath("office")
        # Materialize once so both the report and the bundle use the same input bytes.
        with TemporaryDirectory() as directory:
            paths = [Path(directory) / name for name in ("issued.dxf", "addendum.dxf")]
            for path in paths:
                path.write_bytes(office.joinpath(path.name).read_bytes())
            report = compare_takeoff(*paths, unit="ft")
            if output:
                license_text = distribution("cad-dxf-agent").read_text("licenses/LICENSE")
                if not license_text:
                    raise ValueError("Project license missing from the installed distribution")
                with TemporaryDirectory(dir=output.parent) as staging:
                    staged = Path(staging) / "office.zip"
                    with ZipFile(staged, mode="x", compression=ZIP_DEFLATED) as archive:
                        for path in paths:
                            archive.write(path, path.name)
                        archive.writestr("schedule.json", report.model_dump_json(indent=2) + "\n")
                        archive.writestr("README.md", office.joinpath("README.md").read_bytes())
                        archive.writestr("LICENSE", license_text)
                    os.link(staged, output)
    except (ValueError, OSError, DXFError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2

    print(f"Office partition addendum | cad-analyze {__version__}")
    for row in report.rows:
        amount = "unavailable" if row.delta is None else f"{row.delta:+.2f}"
        print(f"{row.scope}: {amount} {row.unit}")
    if output:
        print(f"Saved {output}. Extract it to open both drawings and review schedule.json.")
    else:
        print("Use --output office.zip to save the drawings, schedule and worked example.")
    return 0
