"""Publish an estimator's reviewed quantities and supporting drawings."""

from __future__ import annotations

import csv
import filecmp
import shutil
import zlib
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TextIO
from zipfile import BadZipFile, ZipFile

from ..core.takeoff_review import QuantityReview, reviewed_amounts, verified_source_drawings
from .formatters import spreadsheet_text
from .packet import publish_packet


def write_review_csv(review: QuantityReview, stream: TextIO) -> None:
    writer = csv.writer(stream, lineterminator="\n", quoting=csv.QUOTE_NONNUMERIC)
    writer.writerow(
        [
            "Row ID",
            "Category",
            "Scope",
            "Unit",
            "Measurement status",
            "Measured before",
            "Measured after",
            "Measured delta",
            "Review status",
            "Reviewed before",
            "Reviewed after",
            "Reviewed delta",
            "Reviewer",
            "Note or RFI",
            "Recorded minutes",
            "Before SHA-256",
            "After SHA-256",
        ]
    )
    latest = review.latest()
    minutes: dict[str, float] = {}
    for entry in review.actions:
        if entry.minutes is not None:
            minutes[entry.row_id] = minutes.get(entry.row_id, 0) + entry.minutes
    for row in review.schedule.rows:
        action = latest.get(row.row_id)
        status = action.decision if action and action.decision != "reopened" else "pending"
        writer.writerow(
            [
                row.row_id,
                row.category.value,
                spreadsheet_text(row.scope),
                spreadsheet_text(row.unit),
                row.status,
                row.before,
                row.after,
                row.delta,
                status,
                *reviewed_amounts(row, action),
                spreadsheet_text(action.reviewer) if action else "",
                spreadsheet_text(action.note) if action else "",
                minutes.get(row.row_id),
                review.schedule.before.sha256,
                review.schedule.after.sha256,
            ]
        )


@contextmanager
def open_quantity_packet(path: Path) -> Iterator[tuple[QuantityReview, Path, Path]]:
    """Stage only the quantity evidence and reconcile the delivered spreadsheet."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        try:
            with ZipFile(path) as archive:
                names = Counter(archive.namelist())
                for name in ("review.json", "before.dxf", "after.dxf", "quantities.csv"):
                    if names[name] != 1:
                        raise ValueError(f"Quantity packet must contain exactly one {name}")
                    with archive.open(name) as source, (root / name).open("xb") as dest:
                        shutil.copyfileobj(source, dest)
        except (BadZipFile, RuntimeError, EOFError, zlib.error) as exc:
            raise ValueError(f"Cannot read quantity packet: {exc}") from exc

        review = QuantityReview.model_validate_json((root / "review.json").read_bytes())
        regenerated = root / "reproduced.csv"
        with regenerated.open("x", encoding="utf-8", newline="") as stream:
            write_review_csv(review, stream)
        if not filecmp.cmp(regenerated, root / "quantities.csv", shallow=False):
            raise ValueError("Delivered quantities.csv differs from the recorded quantity review")
        yield review, root / "before.dxf", root / "after.dxf"


_PACKET_GUIDE = """Quantity review

Start with quantities.csv for all measured and reviewed rows. Match a row ID
to the index in changes.pdf to find the source views for changes and decisions.
The review.json file contains the original schedule, contributing DXF handles, excluded
geometry and the history of corrections, RFIs and sign-off.

The included before.dxf and after.dxf are the source drawings. Their original
names and SHA-256 hashes are recorded in review.json. From a terminal, pass the
received ZIP filename directly to the installed CLI, for example:

cad-analyze review-takeoff quantity-review.zip

The CLI verifies both drawings and the delivered spreadsheet before listing the
review. To verify the measurements using extracted files, run:

cad-analyze review-takeoff review.json --verify --before before.dxf --after after.dxf

The command verifies source measurements. Estimator corrections, notes and
decisions appear separately. Pending rows and RFIs have blank reviewed quantities.
"""


def export_review_packet(review: QuantityReview, before: Path, after: Path, output: Path) -> None:
    from ..core.takeoff_highlights import render_source_highlights

    if output.suffix.lower() != ".zip":
        raise ValueError("Choose a .zip destination for the review packet")
    if output.exists():
        raise FileExistsError(f"Output already exists: {output}")
    with (
        verified_source_drawings(review, before, after) as (first, second),
        TemporaryDirectory(dir=output.parent) as directory,
    ):
        root = Path(directory)
        pdf = root / "changes.pdf"
        render_source_highlights(review, first, second, pdf)
        quantities = root / "quantities.csv"
        with quantities.open("w", encoding="utf-8", newline="") as stream:
            write_review_csv(review, stream)
        publish_packet(
            output,
            {
                "before.dxf": first,
                "after.dxf": second,
                quantities.name: quantities,
                pdf.name: pdf,
                "review.json": (review.model_dump_json(indent=2) + "\n").encode(),
                "README.txt": _PACKET_GUIDE.encode(),
            },
        )
