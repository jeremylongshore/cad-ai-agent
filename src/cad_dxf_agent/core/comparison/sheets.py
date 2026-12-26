"""Pair drawing sheets using source-bound evidence and explicit reviewer decisions."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

from ..review import ReviewError
from ..sheet_manifest import DrawingManifest, LayoutSheet, PageSheet

DrawingSheet = LayoutSheet | PageSheet


class EvidenceGroup(BaseModel):
    before: list[str]
    after: list[str]


class SheetMatch(BaseModel):
    before: str
    after: str
    method: Literal["automatic", "reviewer"]
    evidence: list[str]
    label_changes: dict[str, tuple[str, str]] = Field(default_factory=dict)


class UnresolvedSheet(BaseModel):
    sheet: str
    reason: str
    evidence: list[str]


class SheetCoverage(BaseModel):
    paired: int
    total: int


class SheetComparison(BaseModel):
    schema_version: Literal[1] = 1
    before: DrawingManifest
    after: DrawingManifest
    shared_evidence: dict[str, EvidenceGroup]
    matches: list[SheetMatch]
    unresolved_before: list[UnresolvedSheet]
    unresolved_after: list[UnresolvedSheet]
    before_coverage: SheetCoverage
    after_coverage: SheetCoverage


def _locator(sheet: DrawingSheet) -> str:
    if isinstance(sheet, PageSheet):
        return f"page:{sheet.page_number}"
    return f"layout:{sheet.layout_name}"


def _evidence(sheet: DrawingSheet, fingerprint: str | None) -> set[str]:
    values = []
    if isinstance(sheet, PageSheet):
        if sheet.content_sha256:
            values.append(("printed_content", sheet.content_sha256))
        values.extend((label.field, label.text) for label in sheet.reviewed_labels)
    else:
        values.extend(("sheet_number", n) for n in sheet.sheet_number_candidates)
        values.extend(("sheet_title", title) for title in sheet.sheet_title_candidates)
        if fingerprint:
            values.append(
                ("layout_record", f"{fingerprint}/{sheet.kind}/{sheet.block_record_handle}")
            )
    return {f"{name}:{' '.join(value.split()).casefold()}" for name, value in values}


def _label_changes(old: DrawingSheet, new: DrawingSheet) -> dict[str, tuple[str, str]]:
    changes = {}
    for field in ("sheet_number", "sheet_title"):
        previous = getattr(old, field, None)
        current = getattr(new, field, None)
        if previous and current and previous.casefold().split() != current.casefold().split():
            changes[field] = (previous, current)
    return changes


def _index(evidence: dict[str, set[str]]) -> dict[str, list[str]]:
    index: dict[str, list[str]] = defaultdict(list)
    for locator, keys in evidence.items():
        for key in keys:
            index[key].append(locator)
    return index


def match_sheets(
    before: DrawingManifest, after: DrawingManifest, pairs: Sequence[tuple[str, str]] = ()
) -> SheetComparison:
    old = {_locator(sheet): sheet for sheet in before.sheets}
    new = {_locator(sheet): sheet for sheet in after.sheets}
    if len(old) != len(before.sheets) or len(new) != len(after.sheets):
        raise ValueError("duplicate sheet locator in source manifest")
    old_evidence = {key: _evidence(sheet, before.drawing_fingerprint) for key, sheet in old.items()}
    new_evidence = {key: _evidence(sheet, after.drawing_fingerprint) for key, sheet in new.items()}
    old_index, new_index = _index(old_evidence), _index(new_evidence)
    shared = {
        key: EvidenceGroup(before=old_index[key], after=new_index[key])
        for key in sorted(old_index.keys() & new_index.keys())
    }
    matches: list[SheetMatch] = []
    used_old: set[str] = set()
    used_new: set[str] = set()
    for reviewed_before, reviewed_after in pairs:
        if reviewed_before not in old or reviewed_after not in new:
            raise ReviewError(
                "sheet", f"unknown sheet in reviewed pair {reviewed_before!r} to {reviewed_after!r}"
            )
        if reviewed_before in used_old or reviewed_after in used_new:
            raise ReviewError("sheet", "reviewed sheet pairs must be one-to-one")
        matches.append(
            SheetMatch(
                before=reviewed_before,
                after=reviewed_after,
                method="reviewer",
                evidence=[],
                label_changes=_label_changes(old[reviewed_before], new[reviewed_after]),
            )
        )
        used_old.add(reviewed_before)
        used_new.add(reviewed_after)

    # Inspect ALL candidates, including those explicitly paired by a reviewer. Removing
    # reviewed candidates before testing uniqueness could silently resolve a duplicate.
    def inspect(
        sheet: DrawingSheet, evidence: set[str], side: Literal["before", "after"]
    ) -> tuple[str | None, str, list[str]]:
        keys = sorted(evidence & shared.keys())
        if {"conflicting_sheet_numbers", "conflicting_sheet_titles"}.intersection(sheet.review):
            return None, "conflicting_sheet_labels", keys
        if not keys:
            return None, "no_shared_evidence", keys
        targets = set()
        for key in keys:
            group = shared[key]
            if len(group.before) != 1 or len(group.after) != 1:
                return None, "ambiguous_evidence", keys
            targets.add(group.after[0] if side == "before" else group.before[0])
        if len(targets) != 1:
            return None, "conflicting_correspondences", keys
        return targets.pop(), "counterpart_requires_review", keys

    left_choices = {key: inspect(sheet, old_evidence[key], "before") for key, sheet in old.items()}
    right_choices = {key: inspect(sheet, new_evidence[key], "after") for key, sheet in new.items()}
    if before.source_sha256 == after.source_sha256:
        for key in old.keys() & new.keys():
            decision = (key, "counterpart_paired_by_reviewer", ["same_source_and_sheet"])
            left_choices[key] = decision
            right_choices[key] = decision
    for left, (right, _, evidence) in left_choices.items():
        if right is None or right_choices[right][0] != left:
            continue
        if left in used_old or right in used_new:
            continue
        changes = _label_changes(old[left], new[right])
        if changes and all(key.startswith("printed_content:") for key in evidence):
            # A common drawing template can survive a change in sheet identity.
            reason = "appearance_agrees_but_labels_differ"
            left_choices[left] = (right, reason, evidence)
            right_choices[right] = (left, reason, evidence)
            continue
        matches.append(
            SheetMatch(
                before=left,
                after=right,
                method="automatic",
                evidence=evidence,
                label_changes=changes,
            )
        )
        used_old.add(left)
        used_new.add(right)

    return SheetComparison(
        before=before,
        after=after,
        shared_evidence=shared,
        matches=matches,
        unresolved_before=[
            UnresolvedSheet(sheet=key, reason=reason, evidence=keys)
            for key, (_, reason, keys) in left_choices.items()
            if key not in used_old
        ],
        unresolved_after=[
            UnresolvedSheet(sheet=key, reason=reason, evidence=keys)
            for key, (_, reason, keys) in right_choices.items()
            if key not in used_new
        ],
        before_coverage=SheetCoverage(paired=len(matches), total=len(old)),
        after_coverage=SheetCoverage(paired=len(matches), total=len(new)),
    )
