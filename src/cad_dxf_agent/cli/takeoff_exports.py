"""Publish an estimator's reviewed quantities and supporting drawings."""

from __future__ import annotations

import csv
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TextIO
from zipfile import ZIP_DEFLATED, ZipFile

from ..core.takeoff_review import QuantityReview, reviewed_amounts, verified_source_drawings
from .formatters import spreadsheet_text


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


_PACKET_GUIDE = """Quantity review

Start with quantities.csv for all measured and reviewed rows. Match a row ID
to the index in changes.pdf to find the source views for changes and decisions.
The review.json file contains the original schedule, contributing DXF handles, excluded
geometry and the history of corrections, RFIs and sign-off.

The included before.dxf and after.dxf are the source drawings. Their original
names and SHA-256 hashes are recorded in review.json. To reproduce the measured
schedule, extract all files, open a terminal in this folder and run:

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
        staged = root / "packet.zip"
        with ZipFile(staged, "x", compression=ZIP_DEFLATED) as archive:
            archive.write(first, "before.dxf")
            archive.write(second, "after.dxf")
            archive.write(quantities, quantities.name)
            archive.write(pdf, pdf.name)
            archive.writestr("review.json", review.model_dump_json(indent=2) + "\n")
            archive.writestr("README.txt", _PACKET_GUIDE)
        os.link(staged, output)
