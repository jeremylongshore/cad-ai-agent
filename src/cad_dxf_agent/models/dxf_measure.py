"""Selections and reproducible arithmetic for native model-space measurements."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .coordination import CoordinationResult, Digest, Handle, Index, LengthUnit, Number, Text
from .engineering_rules import RuleReport

Point = tuple[Number, Number, Number]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Face(_Record):
    handle: Handle
    edge: Index | None = None  # zero-based polyline edge, including the closing edge


class ClearSpan(_Record):
    kind: Literal["clear_span"]
    faces: tuple[Face, Face]
    obstructions: tuple[Handle, ...] | None = None


class Route(_Record):
    kind: Literal["route_projected", "route_spatial"]
    links: Annotated[tuple[Handle, ...], Field(min_length=1)]
    obstructions: tuple[Handle, ...] | None = None
    max_elevation: Number | None = None


class Region(_Record):
    outline: Handle
    voids: tuple[Handle, ...]


class AreaRatio(_Record):
    kind: Literal["area_ratio"]
    numerator: Region
    denominator: Region


class Selection(_Record):
    schema_version: Annotated[int, Field(strict=True, ge=1, le=1)]
    level: Text | None = None
    elevation: Number | None = None
    unit: LengthUnit
    measure: Annotated[ClearSpan | Route | AreaRatio, Field(discriminator="kind")]


class Leg(_Record):
    handle: Handle
    start: Point
    end: Point
    projected: Number
    spatial: Number


class PathLengths(_Record):
    legs: tuple[Leg, ...]
    projected: Number
    spatial: Number


class Witness(_Record):
    start: Point
    end: Point
    span: Number
    overlap: Number


class Area(_Record):
    gross: Number
    deductions: tuple[Number, ...]
    net: Number


class Areas(_Record):
    numerator: Area
    denominator: Area
    ratio: Number


class Trace(_Record):
    source_sha256: Digest
    selection: Selection
    drawing_unit: Text
    scale: Number | None
    calculation: Witness | PathLengths | Areas | None


class MeasurementReport(_Record):
    schema_version: Literal[1] = 1
    trace: Trace
    result: CoordinationResult | RuleReport
