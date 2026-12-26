"""Reproduce the derived evidence in a portable sheet correspondence report."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from ..pdf_measure import read_evidence_json
from ..review import ReviewError
from ..sheet_manifest import (
    DrawingManifest,
    LayoutSheet,
    ManifestSourceChangedError,
    PageSheet,
    build_manifest,
)
from .sheets import SheetComparison, match_sheets


def _original(source: Path, saved: DrawingManifest, side: str) -> DrawingManifest:
    labels = tuple(
        label
        for sheet in saved.sheets
        if isinstance(sheet, PageSheet)
        for label in sheet.reviewed_labels
    )
    if source.suffix.lower() != "." + saved.source_format:
        raise ReviewError("sheet", f"Saved report does not match the {side} drawing.")
    try:
        manifest = build_manifest(
            source,
            saved.supplied_revision,
            reviewed_labels=labels,
            expected_sha256=saved.source_sha256,
        )
    except ManifestSourceChangedError as exc:
        raise ReviewError("sheet", f"Saved report does not match the {side} drawing.") from exc
    # Filenames are display metadata. Never resolve a path recorded in a report.
    return manifest.model_copy(update={"filename": saved.filename})


def _prior_title_support(manifest: DrawingManifest) -> DrawingManifest:
    sheets = [
        sheet.model_copy(
            update={
                "sheet_title": None,
                "sheet_title_candidates": [],
                "review": [
                    reason for reason in sheet.review if reason != "conflicting_sheet_titles"
                ],
            }
        )
        if isinstance(sheet, LayoutSheet)
        else sheet
        for sheet in manifest.sheets
    ]
    return manifest.model_copy(update={"sheets": sheets})


def _same_json(actual: object, expected: object) -> bool:
    """Compare JSON values without treating a boolean as a numeric coordinate or version."""
    if isinstance(expected, dict):
        return (
            isinstance(actual, dict)
            and actual.keys() == expected.keys()
            and all(_same_json(actual[key], value) for key, value in expected.items())
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(_same_json(left, right) for left, right in zip(actual, expected, strict=True))
        )
    return actual == expected and isinstance(actual, bool) == isinstance(expected, bool)


def resume_sheet_report(
    source: Path, before: Path, after: Path, pairs: Sequence[tuple[str, str]] | None = None
) -> SheetComparison:
    try:
        raw = read_evidence_json(source)
        if (
            not isinstance(raw, dict)
            or type(raw.get("schema_version")) is not int
            or raw["schema_version"] != 1
        ):
            raise ReviewError("sheet", "Unsupported sheet report version.")
        saved = SheetComparison.model_validate_json(json.dumps(raw, allow_nan=False), strict=True)
    except (ValidationError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Invalid saved sheet report.") from exc
    old = _original(before, saved.before, "before")
    new = _original(after, saved.after, "after")
    reviewed = [
        (entry.before, entry.after) for entry in saved.matches if entry.method == "reviewer"
    ]
    reproduced = match_sheets(old, new, reviewed)
    expected = reproduced.model_dump(mode="json")
    # The earliest v1 writer had no native DXF sheet-title fields. Verify its
    # original evidence before returning the current matcher's inventory.
    layouts = [
        sheet
        for side in ("before", "after")
        for sheet in raw[side]["sheets"]
        if sheet.get("kind") in ("model", "paper")
    ]
    if layouts and all(
        "sheet_title_candidates" not in sheet and "sheet_title" not in sheet for sheet in layouts
    ):
        legacy = match_sheets(_prior_title_support(old), _prior_title_support(new), reviewed)
        expected = legacy.model_dump(mode="json")
        for side in ("before", "after"):
            for entry in expected[side]["sheets"]:
                if entry["kind"] != "pdf":
                    del entry["sheet_title"], entry["sheet_title_candidates"]
    if not _same_json(raw, expected):
        raise ReviewError(
            "sheet", "Saved sheet evidence does not reproduce from the original drawings."
        )
    return reproduced if pairs is None else match_sheets(old, new, pairs)
