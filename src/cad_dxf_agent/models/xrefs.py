"""Portable drawing identities and per-instance DXF reference coverage."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from .coordination import Digest, DxfSource, Insertion, Row

XYZ = tuple[FiniteFloat, FiniteFloat, FiniteFloat]
Status = Literal[
    "resolved",
    "nested_overlay",
    "unloaded",
    "self_reference",
    "cycle",
    "outside_root",
    "absolute_path",
    "ambiguous",
    "missing",
    "invalid_path",
    "unsupported_format",
    "unreadable",
    "unknown_units",
    "unit_conflict",
    "scale_conflict",
    "local_cycle",
    "missing_definition",
    "depth_limit",
]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Drawing(Record):
    path: str
    sha256: Digest
    units: str
    base_point: XYZ


class Reference(Record):
    parent: str
    host_layout: str
    source: DxfSource
    instance: tuple[Insertion, ...]
    block: str
    kind: Literal["attachment", "overlay", "local"]
    recorded_path: str
    target: str | None = None
    remapped: bool = False
    status: Status
    cycle: tuple[str, ...] = ()
    scale: XYZ
    rotation_deg: FiniteFloat
    insertion: XYZ
    extrusion: XYZ
    block_base: XYZ
    block_units: int
    expected_unit_scale: FiniteFloat | None = None
    # Row-major 3 x 4 affine map from child model coordinates to host layout WCS.
    to_host: tuple[Row, Row, Row] | None = None


class ReferenceReport(Record):
    schema_version: Literal[1] = 1
    host: str
    drawings: tuple[Drawing, ...]
    references: tuple[Reference, ...]
    resolved: int
    excluded_overlays: int
    unresolved: int
    coverage: Literal["complete", "incomplete"]
    # Indices of unresolved placements that can affect each host layout's quantities.
    quantity_gaps: dict[str, tuple[Annotated[int, Field(ge=0)], ...]]
