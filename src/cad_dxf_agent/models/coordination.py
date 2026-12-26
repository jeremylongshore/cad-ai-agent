"""Immutable evidence shared by CAD operations. Existing packet versions remain separate."""

from __future__ import annotations

import math
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Handle = Annotated[str, StringConstraints(to_upper=True, pattern=r"^[1-9A-Fa-f][0-9A-Fa-f]{0,15}$")]
Text = Annotated[str, StringConstraints(min_length=1, max_length=1024, pattern=r"\S")]
Number = Annotated[float, Field(strict=True, allow_inf_nan=False)]
Index = Annotated[int, Field(strict=True, ge=0)]
LengthUnit = Literal["mm", "cm", "m", "in", "ft", "yd"]
Unit = Literal[
    "mm", "cm", "m", "in", "ft", "yd", "mm2", "cm2", "m2", "in2", "ft2", "yd2", "count", "ratio"
]
Row = tuple[Number, Number, Number, Number]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Insertion(_Record):
    """One parent INSERT, including the zero-based cell of an array."""

    parent_sha256: Digest
    handle: Handle
    row: Index = 0
    column: Index = 0


class DxfSource(_Record):
    kind: Literal["dxf"]
    source_sha256: Digest
    layout: Text
    handle: Handle
    instance_path: tuple[Insertion, ...] = ()


class PdfSource(_Record):
    kind: Literal["pdf"]
    source_sha256: Digest
    page: Annotated[int, Field(strict=True, ge=1)]
    crop: Row  # left, bottom, right, top in the original PDF coordinate frame
    rotation: Literal[0, 90, 180, 270]
    calibration_sha256: Digest

    @field_validator("rotation", mode="before")
    @classmethod
    def quarter_turn(cls, value: object) -> int:
        if type(value) is not int:
            raise ValueError("expected integer rotation in degrees")
        return value

    @model_validator(mode="after")
    def positive_crop(self) -> Self:
        left, bottom, right, top = self.crop
        if not (left < right and bottom < top):
            raise ValueError("PDF crop must have positive width and height")
        return self


class IfcSource(_Record):
    kind: Literal["ifc"]
    source_sha256: Digest
    global_id: Annotated[str, Field(pattern=r"^[0-3][0-9A-Za-z_$]{21}$")]


Source = Annotated[DxfSource | PdfSource | IfcSource, Field(discriminator="kind")]


class Placement(_Record):
    """Apply the row-major affine matrix, then the positive coordinate unit scale."""

    source_frame: Text
    target_frame: Text
    matrix: tuple[Row, Row, Row]
    unit_scale: Annotated[Number, Field(gt=0)]
    target_unit: LengthUnit

    @model_validator(mode="after")
    def invertible(self) -> Self:
        (a, b, c, _), (d, e, f, _), (g, h, i, _) = self.matrix
        det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
        if not math.isfinite(det) or det == 0:
            raise ValueError("placement must be invertible")
        return self


class Scope(_Record):
    layouts: tuple[Text, ...] = ()
    levels: tuple[Text, ...] = ()
    exclusions: tuple[Text, ...] = ()


class Policy(_Record):
    name: Text
    version: Text
    tolerance: Annotated[Number, Field(ge=0)]


class Confidence(_Record):
    method: Text
    score: Annotated[Number, Field(ge=0, le=1)]


class _SourceRef(_Record):
    source_index: Index


class Observation(_SourceRef):
    description: Text
    transform: Placement | None = None
    confidence: Confidence | None = None


class Gap(_SourceRef):
    reason: Text


class Coverage(_Record):
    eligible: Index
    evaluated: Index
    unresolved: tuple[Gap, ...] = ()

    @model_validator(mode="after")
    def reconcile(self) -> Self:
        if self.evaluated + len(self.unresolved) != self.eligible:
            raise ValueError("evaluated and unresolved counts must account for all eligible items")
        return self


class Artifact(_Record):
    role: Text
    media_type: Text
    sha256: Digest
    byte_length: Index
    generator: Text
    member: Text

    @field_validator("member")
    @classmethod
    def relative_member(cls, name: str) -> str:
        if any(part in ("", ".", "..") for part in name.split("/")) or any(
            c in name for c in ("\\", ":", "\x00")
        ):
            raise ValueError("artifact must use a relative member name")
        return name


class CoordinationResult(_Record):
    """A single result. A partial observation never supplies the overall value."""

    schema_version: Literal[1]
    operation: Text
    policy: Policy
    sources: Annotated[tuple[Source, ...], Field(min_length=1)]
    scope: Scope
    coverage: Coverage
    status: Literal["complete", "partial", "review", "unavailable", "rejected"]
    value: Number | None
    unit: Unit
    reason: Text | None = None
    evidence: tuple[Observation, ...] = ()
    warnings: tuple[Text, ...] = ()
    artifacts: tuple[Artifact, ...] = ()

    @field_validator("schema_version", mode="before")
    @classmethod
    def check_version(cls, value: object) -> int:
        if type(value) is not int or value != 1:
            raise ValueError("unsupported coordination schema version")
        return value

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if len(set(self.sources)) != len(self.sources):
            raise ValueError("duplicate source locator")
        if len({a.member for a in self.artifacts}) != len(self.artifacts):
            raise ValueError("duplicate artifact member")
        for item in (*self.evidence, *self.coverage.unresolved):
            if item.source_index >= len(self.sources):
                raise ValueError("evidence refers to an unknown source")
        for observation in self.evidence:
            if (
                observation.transform
                and self.unit not in ("count", "ratio")
                and observation.transform.target_unit != self.unit.removesuffix("2")
            ):
                raise ValueError("placement and result units disagree")
        if self.status == "complete":
            if self.coverage.unresolved or not self.coverage.evaluated or not self.evidence:
                raise ValueError("a complete result requires evaluated evidence without gaps")
            if self.value is None:
                raise ValueError("complete result needs a measured value")
            if self.unit == "count" and not self.value.is_integer():
                raise ValueError("count must be an integer")
        elif self.value is not None or self.reason is None:
            raise ValueError("incomplete results need a reason and a null value")
        if self.status == "partial" and not (
            self.coverage.unresolved and self.coverage.evaluated and self.evidence
        ):
            raise ValueError("partial result requires both evaluated evidence and unresolved items")
        return self

    def verify_sources(self, digests: set[str]) -> None:
        """Compare the complete input revision set to independently computed digests."""
        expected = {source.source_sha256 for source in self.sources}
        for source in self.sources:
            if isinstance(source, DxfSource):
                expected.update(step.parent_sha256 for step in source.instance_path)
            elif isinstance(source, PdfSource):
                expected.add(source.calibration_sha256)
        if expected != digests:
            raise ValueError("source revisions differ from coordination evidence")
