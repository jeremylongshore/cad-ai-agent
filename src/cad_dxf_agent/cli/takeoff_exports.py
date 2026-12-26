"""Publish an estimator's reviewed quantities and supporting drawings."""

from __future__ import annotations

import csv
import filecmp
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TextIO

from ..core.takeoff_comparison import ConfirmedUnitSource, TakeoffComparison
from ..core.takeoff_review import QuantityReview, reviewed_amounts, verified_source_drawings
from .formatters import spreadsheet_text
from .packet import copy_packet_member, publish_packet, read_packet
from .quantity_table import source_page_numbers, source_targets, write_quantity_html


def source_unit_columns(schedule: TakeoffComparison) -> tuple[list[str], list[str]]:
    headers: list[str] = []
    values: list[str] = []
    if any(isinstance(source, ConfirmedUnitSource) for source in (schedule.before, schedule.after)):
        for label, source in (("Before", schedule.before), ("After", schedule.after)):
            headers.extend([f"{label} source unit", f"{label} unit basis"])
            basis = (
                source.unit_confirmation.basis
                if isinstance(source, ConfirmedUnitSource)
                else "DXF $INSUNITS"
            )
            values.extend([source.drawing_unit, spreadsheet_text(basis)])
    return headers, values


def write_review_csv(review: QuantityReview, stream: TextIO) -> None:
    writer = csv.writer(stream, lineterminator="\n", quoting=csv.QUOTE_NONNUMERIC)
    unit_headers, unit_values = source_unit_columns(review.schedule)
    linked = review.review_version >= 2
    pages = source_page_numbers(review) if linked else {}
    source_headers = ["Before source", "After source"] if linked else []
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
            *unit_headers,
            *source_headers,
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
                *unit_values,
                *(source_targets(pages.get(row.row_id)) if linked else ()),
            ]
        )


@contextmanager
def open_quantity_packet(
    path: Path, *, require_manifest: bool = False, max_member_bytes: int | None = None
) -> Iterator[tuple[QuantityReview, Path, Path]]:
    """Stage only the quantity evidence and reconcile the delivered spreadsheet."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        with read_packet(
            path, "dxf-review", require_manifest=require_manifest, max_member_bytes=max_member_bytes
        ) as archive:
            linked = "quantities.html" in archive.namelist()
            if linked:
                if archive.namelist().count("changes.pdf") != 1:
                    raise ValueError("Linked quantity packet must contain exactly one changes.pdf")
                with archive.open("changes.pdf") as pdf:
                    if pdf.read(5) != b"%PDF-":
                        raise ValueError("Linked changes.pdf is not a PDF")
                copy_packet_member(
                    archive, "quantities.html", root / "quantities.html", max_bytes=max_member_bytes
                )
            for name in ("review.json", "before.dxf", "after.dxf", "quantities.csv"):
                copy_packet_member(archive, name, root / name, max_bytes=max_member_bytes)

        review = QuantityReview.model_validate_json((root / "review.json").read_bytes())
        if review.review_version >= 2 and not linked:
            raise ValueError("Linked quantity packet must contain quantities.html")
        regenerated = root / "reproduced.csv"
        with regenerated.open("x", encoding="utf-8", newline="") as stream:
            write_review_csv(review, stream)
        if not filecmp.cmp(regenerated, root / "quantities.csv", shallow=False):
            raise ValueError("Delivered quantities.csv differs from the recorded quantity review")
        if linked:
            html = root / "reproduced.html"
            with html.open("x", encoding="utf-8", newline="") as stream:
                write_quantity_html(review, stream)
            if not filecmp.cmp(html, root / "quantities.html", shallow=False):
                raise ValueError(
                    "Delivered quantities.html differs from the recorded quantity review"
                )
        yield review, root / "before.dxf", root / "after.dxf"


_PACKET_GUIDE = """Quantity review

Extract the ZIP into one folder and open quantities.html in your browser. Each
row links to its before and after pages in changes.pdf or its original DXFs.
Use quantities.csv for the spreadsheet. Version 2 reviews include the same links.
The review.json file contains the original schedule, contributing DXF handles, excluded
geometry and the history of corrections, RFIs and sign-off.

The included before.dxf and after.dxf are the source drawings. Their original
names and SHA-256 hashes are recorded in review.json. In the self-hosted browser,
choose Documents > Open DXF review packet and select this ZIP to verify the sources,
inspect highlighted rows, record decisions and download the continued review.
From a terminal, pass the
received ZIP filename directly to the installed CLI, for example:

cad-analyze review-takeoff quantity-review.zip

The CLI verifies both drawings and the delivered spreadsheet before listing the
review. To verify the measurements using extracted files, run:

cad-analyze review-takeoff review.json --verify --before before.dxf --after after.dxf

The command verifies source measurements. Estimator corrections, notes and
decisions appear separately. Pending rows and RFIs have blank reviewed quantities.
"""


def export_review_packet(
    review: QuantityReview, before: Path, after: Path, output: Path, *, with_manifest: bool = False
) -> None:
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
        html = root / "quantities.html"
        with html.open("x", encoding="utf-8", newline="") as stream:
            write_quantity_html(review, stream)
        publish_packet(
            output,
            {
                "before.dxf": first,
                "after.dxf": second,
                quantities.name: quantities,
                pdf.name: pdf,
                html.name: html,
                "review.json": (review.model_dump_json(indent=2) + "\n").encode(),
                "README.txt": _PACKET_GUIDE.encode(),
            },
            manifest="dxf-review" if with_manifest else None,
        )
