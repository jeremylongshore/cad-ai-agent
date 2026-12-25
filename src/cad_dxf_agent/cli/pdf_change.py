"""Compare calibrated PDF measurements and replay a saved change from both originals."""

from __future__ import annotations

import csv
import filecmp
import shutil
import sys
from argparse import Namespace
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from typing import cast

from ..core.pdf_measure import (
    UNITS,
    Unit,
    read_evidence_json,
    read_measurement,
    verified_measurement,
)
from ..core.pdf_quantity_change import PdfQuantityChange, compare_pdf_measurements
from ..core.sheet_manifest import new_text_output, save_sidecar
from .formatters import model_json, spreadsheet_text
from .packet import copy_packet_member, publish_packet, read_packet


def _save_change(change: PdfQuantityChange, output: Path, before: Path, after: Path) -> None:
    if output.suffix.lower() == ".json":
        save_sidecar(change, output)
    elif output.suffix.lower() == ".csv":
        with new_text_output(output) as stream:
            writer = csv.writer(stream, quoting=csv.QUOTE_NONNUMERIC, lineterminator="\n")
            writer.writerow(
                [
                    "Scope",
                    "Unit",
                    "Before",
                    "After",
                    "Delta",
                    "Before PDF",
                    "Before SHA-256",
                    "Before page",
                    "After PDF",
                    "After SHA-256",
                    "After page",
                ]
            )
            writer.writerow(
                [
                    spreadsheet_text(change.scope),
                    change.unit,
                    change.before_quantity,
                    change.after_quantity,
                    change.delta,
                    spreadsheet_text(before.name),
                    change.before.frame.source_sha256,
                    change.before.frame.page,
                    spreadsheet_text(after.name),
                    change.after.frame.source_sha256,
                    change.after.frame.page,
                ]
            )
    else:
        raise ValueError("choose a .json evidence file, .csv spreadsheet or .zip packet")


_PACKET_GUIDE = """PDF quantity change

change.csv shows the before and after quantities in the common reporting unit.
change.json contains the verified measurements and signed difference.
Each revision folder includes its original drawing in source/, full calibration
in calibration.json, and a two-page marked.pdf with the sheet and trace detail.
The marks preserve the units of the original measurement.

In the workstation, open Compare PDF quantities, choose Open a review ZIP,
select this archive and click Verify review ZIP to inspect both sources.

To verify the received quantities and spreadsheet with a PDF-enabled CLI, pass
the ZIP filename directly, for example:

cad-analyze review-pdf-change pdf-change.zip --output replay.csv

To inspect the marked pages, open before/marked.pdf and after/marked.pdf.
If working with extracted files, you can also replay them from the packet
folder (POSIX shell):

cad-analyze review-pdf-change change.json \\
  --before-source before/source/* --before-calibration before/calibration.json \\
  --after-source after/source/* --after-calibration after/calibration.json \\
  --output replay.csv

Compare replay.csv with change.csv. On other shells supply each PDF's path.
"""


def _portable_source_name(name: str) -> bool:
    return (
        bool(name)
        and not name.startswith(".")
        and not any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name)
        and not PureWindowsPath(name).is_reserved()
    )


def _packet_inputs(args: Namespace, root: Path) -> Namespace:
    inputs = vars(args).copy()
    with read_packet(args.change, "pdf-change", require_manifest=args.require_manifest) as archive:
        inputs["change"] = root / "change.json"
        for name in ("change.json", "change.csv"):
            copy_packet_member(archive, name, root / name)
        for side in ("before", "after"):
            prefix = f"{side}/source/"
            names = [
                entry.filename[len(prefix) :]
                for entry in archive.infolist()
                if entry.filename.startswith(prefix) and not entry.is_dir()
            ]
            if (
                len(names) != 1
                or not _portable_source_name(names[0])
                or Path(names[0]).suffix.lower() != ".pdf"
            ):
                raise ValueError(f"PDF change packet requires one PDF filename in {prefix}")
            folder = root / side
            source = folder / "source" / names[0]
            source.parent.mkdir(parents=True)
            scale = folder / "calibration.json"
            copy_packet_member(archive, prefix + source.name, source)
            copy_packet_member(archive, f"{side}/calibration.json", scale)
            inputs[side + "_source"] = source
            inputs[side + "_calibration"] = scale
    return Namespace(**inputs)


def _export_packet(change: PdfQuantityChange, args: Namespace) -> None:
    from ..core.pdf_measure_highlights import export_review

    output = args.output
    if output.exists():
        raise FileExistsError(f"Output already exists: {output}")
    with TemporaryDirectory(dir=output.parent) as directory:
        root = Path(directory)
        sources = []
        for side, report, source, scale in (
            ("before", change.before, args.before_source, args.before_calibration),
            ("after", change.after, args.after_source, args.after_calibration),
        ):
            folder = root / side
            (folder / "source").mkdir(parents=True)
            # Keep paths portable when a POSIX filename contains a Windows separator or device.
            name = source.name
            if not _portable_source_name(name):
                name = side + ".pdf"
            drawing = folder / "source" / name
            calibration = folder / "calibration.json"
            shutil.copyfile(source, drawing)
            shutil.copyfile(scale, calibration)
            with verified_measurement(report, drawing, calibration) as (verified, page):
                export_review(page, verified, drawing.name, folder / "marked.pdf")
            sources.append(drawing)
        _save_change(change, root / "change.csv", *sources)
        save_sidecar(change, root / "change.json")
        members: dict[str, Path | bytes] = {
            path.relative_to(root).as_posix(): path for path in root.rglob("*") if path.is_file()
        }
        members["README.txt"] = _PACKET_GUIDE.encode()
        publish_packet(output, members, manifest="pdf-change" if args.with_manifest else None)


def _compare_and_export(args: Namespace, delivered_csv: Path | None = None) -> None:
    saved = None
    if args.command == "review-pdf-change":
        saved = PdfQuantityChange.model_validate(read_evidence_json(args.change))
        unit = saved.unit.removesuffix("2")
        if unit not in UNITS:
            raise ValueError("unknown comparison unit")
        before, after, scope, decimals = saved.before, saved.after, saved.scope, saved.decimals
    else:
        before, after = read_measurement(args.before), read_measurement(args.after)
        scope, decimals, unit = args.scope, args.decimals, args.unit
    change = compare_pdf_measurements(
        before,
        after,
        before_source=args.before_source,
        after_source=args.after_source,
        before_calibration=args.before_calibration,
        after_calibration=args.after_calibration,
        unit=cast(Unit, unit),
        scope=scope,
        decimals=decimals,
    )
    if saved is not None and saved != change:
        raise ValueError("saved quantity change differs from the source-verified comparison")
    if delivered_csv is not None:
        reproduced = delivered_csv.with_name("reproduced.csv")
        _save_change(change, reproduced, args.before_source, args.after_source)
        if not filecmp.cmp(reproduced, delivered_csv, shallow=False):
            raise ValueError("Delivered change.csv differs from the source-verified PDF quantities")
    if args.output and args.output.suffix.lower() == ".zip":
        _export_packet(change, args)
    elif args.output:
        _save_change(change, args.output, args.before_source, args.after_source)
    if args.json:
        print(model_json(change))
    else:
        prefix = "Verified " if saved is not None else ""
        print(
            f"{prefix}{change.before_quantity} -> {change.after_quantity} {change.unit} "
            f"(change {change.delta:+f} {change.unit})"
        )


def cmd_pdf_change(args: Namespace) -> int:
    try:
        if args.with_manifest and (not args.output or args.output.suffix.lower() != ".zip"):
            raise ValueError("--with-manifest requires a .zip output")
        if args.command == "review-pdf-change":
            if args.require_manifest and args.change.suffix.lower() != ".zip":
                raise ValueError("--require-manifest requires an input ZIP")
            sources = (
                args.before_source,
                args.before_calibration,
                args.after_source,
                args.after_calibration,
            )
            if args.change.suffix.lower() == ".zip":
                if any(sources):
                    raise ValueError(
                        "A PDF change ZIP supplies both originals and calibrations; "
                        "omit external source and calibration options"
                    )
                with TemporaryDirectory() as directory:
                    root = Path(directory)
                    _compare_and_export(_packet_inputs(args, root), root / "change.csv")
                return 0
            if not all(sources):
                raise ValueError(
                    "A change JSON requires --before-source, --before-calibration, "
                    "--after-source and --after-calibration"
                )
        _compare_and_export(args)
    except (ValueError, OSError, ImportError, ArithmeticError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    return 0


def add_pdf_change_commands(sub):
    compare = sub.add_parser(
        "compare-pdf-measurements",
        help="Compare verified quantities for the same scope on two PDF revisions",
    )
    compare.add_argument("before", type=Path, help="Saved measurement on the issued PDF")
    compare.add_argument("after", type=Path, help="Saved measurement on the revised PDF")
    compare.add_argument(
        "--scope", required=True, help="Scope selected by the reviewer on both drawings"
    )
    compare.add_argument(
        "--unit", choices=tuple(UNITS), required=True, help="Common length unit (squared for areas)"
    )
    compare.add_argument(
        "--decimals",
        type=int,
        choices=range(7),
        default=2,
        help="Decimal places for the two quantities and their difference (default 2)",
    )
    review = sub.add_parser(
        "review-pdf-change",
        help="Replay a saved PDF quantity change from both original PDFs and calibration files",
    )
    review.add_argument(
        "change", type=Path, help="Saved comparison JSON or PDF quantity change ZIP"
    )
    review.add_argument(
        "--require-manifest",
        action="store_true",
        help="Reject an input ZIP without a v1 file inventory",
    )
    for parser in (compare, review):
        parser.add_argument(
            "--with-manifest",
            action="store_true",
            help="Include a v1 file inventory in a .zip output",
        )
        for side in ("before", "after"):
            parser.add_argument(
                f"--{side}-source",
                type=Path,
                required=parser is compare,
                help=f"Original {side} PDF for loose evidence files",
            )
            parser.add_argument(
                f"--{side}-calibration",
                type=Path,
                required=parser is compare,
                help=f"Complete {side} calibration JSON for loose evidence files",
            )
        parser.add_argument(
            "--json", action="store_true", help="Print the full comparison evidence"
        )
        parser.add_argument(
            "--output",
            type=Path,
            help="Save a new .json evidence file, .csv spreadsheet or .zip review packet",
        )
        parser.set_defaults(handler=cmd_pdf_change)
