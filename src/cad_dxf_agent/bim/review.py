"""Replay IFC measurements before accepting a review or publishing an issue file."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, ValidationError, model_validator

from .federation import IDENTITY, _alignment_id
from .inventory import Digest, Matrix, _Record
from .solids import Policy, SolidReport, check_solids

MAX_REVIEW = 32 * 1024 * 1024
MAX_DECISIONS = 4000


class Decision(_Record):
    pair_id: Digest
    action: Literal["follow_up", "accept", "reopen"]
    reviewer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class Review(_Record):
    schema_version: Literal[1] = 1
    operation: Literal["ifc.review"] = "ifc.review"
    report: SolidReport
    history: Annotated[tuple[Decision, ...], Field(max_length=MAX_DECISIONS)]
    checksum: Digest

    @model_validator(mode="after")
    def validate_record(self) -> Self:
        if not self.report.alignment_confirmed or not self.report.alignment_id:
            raise ValueError("Review the alignment before saving results")
        if self.checksum != _checksum(self.report, self.history):
            raise ValueError("Review checksum differs")
        issues = {row.pair_id for row in self.report.results if row.violation}
        for item in self.history:
            if item.pair_id not in issues:
                raise ValueError("Choose a measured violation from this check")
        if len(self.model_dump_json().encode()) + 1 > MAX_REVIEW:
            raise ValueError("Review exceeds 32 MiB. Narrow the class filter")
        return self

    @classmethod
    def create(cls, report: SolidReport, history: tuple[Decision, ...] = ()) -> Review:
        return cls(report=report, history=history, checksum=_checksum(report, history))


def _checksum(report: SolidReport, history: tuple[Decision, ...]) -> str:
    # Detect accidental changes to a handoff. This does not authenticate a reviewer.
    digest = hashlib.sha256(b"ifc.review/v1\0" + report.model_dump_json().encode())
    for item in history:
        digest.update(b"\0" + item.model_dump_json().encode())
    return digest.hexdigest()


Frame = Matrix | Literal["shared"]


class CheckRequest(_Record):
    transform: Frame
    confirmation: Digest
    policy: Policy


def measure(reference: Path, moving: Path, request: CheckRequest) -> Review:
    report = check_solids(
        reference,
        moving,
        transform=IDENTITY if request.transform == "shared" else request.transform,
        confirmation=request.confirmation,
        policy=request.policy,
    )
    if not report.alignment_confirmed:
        raise ValueError("Alignment changed. Preview both models again")
    return Review.create(report)


def replay(reference: Path, moving: Path, saved: Path, decision: Decision | None = None) -> Review:
    """Import a confirmed ifc-clashes JSON or recheck a previously saved review."""
    with saved.open("rb") as stream:
        data = stream.read(MAX_REVIEW + 1)
    if len(data) > MAX_REVIEW:
        raise ValueError("Choose a review up to 32 MiB")
    try:
        try:
            review = Review.model_validate_json(data)
        except ValidationError:
            review = Review.create(SolidReport.model_validate_json(data))
    except ValidationError:
        raise ValueError("Invalid or changed IFC report or decision history") from None
    report = review.report
    transform = report.moving_to_reference_m
    if transform is None or report.alignment_id is None:
        raise ValueError("Choose a confirmed IFC check")
    # The original --shared-frame preview hashes integer coordinates. A saved
    # Matrix stores floats, so restore that spelling only for the exact legacy ID.
    if transform == IDENTITY and report.alignment_id == _alignment_id(
        report.reference, report.moving, IDENTITY
    ):
        transform = IDENTITY
    actual = check_solids(
        reference,
        moving,
        transform=transform,
        confirmation=report.alignment_id,
        policy=report.policy,
    )
    if actual != report:
        raise ValueError("Cannot reproduce this check. Verify both IFC files, order and versions")
    if decision is None:
        return review
    return Review.create(actual, (*review.history, decision))
