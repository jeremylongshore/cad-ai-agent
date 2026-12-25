"""Typed IFC inventory boundary. Native code handles only an immutable byte snapshot."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated, Literal, Self, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from . import inventory_worker as worker

Guid = Annotated[str, Field(pattern=r"^[0-3][0-9A-Za-z_$]{21}$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
StepId = Annotated[int, Field(gt=0)]
Row = tuple[float, float, float, float]
Matrix = tuple[Row, Row, Row]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, frozen=True)


class Identity(_Record):
    global_id: Guid
    name: str | None
    ifc_class: str


class Locator(_Record):
    kind: Literal["ifc"]
    source_sha256: Digest
    global_id: Guid


class LocalPlacement(_Record):
    step_id: StepId
    matrix: Matrix


class Placement(_Record):
    steps: Annotated[tuple[LocalPlacement, ...], Field(min_length=1, max_length=worker.MAX_DEPTH)]
    matrix: Matrix
    origin_m: tuple[float, float, float]


class Property(_Record):
    owner: Literal["type", "instance"]
    set_id: Guid
    set_name: str | None
    name: str
    value_type: str | None
    value: str | float | int | bool | None
    unit_step_id: StepId | None


class Representation(_Record):
    step_id: StepId
    identifier: str | None
    kind: str | None
    items: tuple[str, ...]


class Element(_Record):
    step_id: StepId
    source: Locator
    ifc_class: str
    name: str | None
    storey: Identity | None
    placement: Placement | None
    representations: tuple[Representation, ...]
    properties: tuple[Property, ...]
    review: tuple[str, ...]


class Inventory(_Record):
    schema_version: Literal[1]
    schema_id: Literal["IFC4"]
    source_sha256: Digest
    backend_version: str
    project: Identity
    unit: Literal["m", "mm", "cm"]
    metres_per_unit: float
    element_count: Annotated[int, Field(ge=0, le=worker.MAX_ELEMENTS)]
    review_count: int
    elements: tuple[Element, ...]

    @model_validator(mode="after")
    def reconcile(self) -> Self:
        if (self.unit, self.metres_per_unit) not in worker.UNITS.values():
            raise ValueError("Incorrect IFC unit scale")
        if self.element_count != len(self.elements) or self.review_count != sum(
            bool(item.review) for item in self.elements
        ):
            raise ValueError("Inconsistent IFC inventory counts")
        if len({item.source for item in self.elements}) != self.element_count:
            raise ValueError("Duplicate IFC source")
        for item in self.elements:
            if item.source.source_sha256 != self.source_sha256:
                raise ValueError("Inconsistent IFC source")
            if item.placement and item.placement.origin_m != tuple(
                row[3] * self.metres_per_unit for row in item.placement.matrix
            ):
                raise ValueError("Inconsistent IFC origin")
        return self


Point = tuple[float, float, float]
Bounds = tuple[Point, Point]


class Mesh(_Record):
    step_id: StepId
    bounds_m: Bounds | None
    exclusion: Annotated[str, Field(min_length=1)] | None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        if (self.bounds_m is None) == (self.exclusion is None):
            raise ValueError("Expected either bounds or an exclusion")
        if self.bounds_m:
            low, high = self.bounds_m
            if any(a > b for a, b in zip(low, high, strict=True)):
                raise ValueError("Inverted IFC bounds")
        return self


class GeometryInventory(Inventory):
    geometry: tuple[Mesh, ...]

    @model_validator(mode="after")
    def match_steps(self) -> Self:
        steps = [item.step_id for item in self.elements]
        if len(set(steps)) != len(steps) or [g.step_id for g in self.geometry] != steps:
            raise ValueError("IFC mesh coverage differs from inventory")
        return self


Report = TypeVar("Report", bound=Inventory)


def snapshot(source: Path) -> bytes:
    if not stat.S_ISREG(source.stat().st_mode):
        raise ValueError("Expected a regular IFC file")
    with source.open("rb") as stream:
        data = stream.read(worker.MAX_INPUT + 1)
    if not data or len(data) > worker.MAX_INPUT:
        raise ValueError("Expected a non-empty IFC file up to 32 MiB")
    return data


def _read_model(source: Path, schema: type[Report], transform: Matrix | None) -> Report:
    if find_spec("ifcopenshell") is None:
        raise ValueError("Install the optional BIM backend with pip install 'cad-dxf-agent[bim]'")
    data = snapshot(source)
    command = [sys.executable, "-I", worker.__file__]
    if transform is not None:
        command.append(json.dumps(transform, allow_nan=False))
    try:
        result = subprocess.run(  # noqa: S603 - fixed interpreter and packaged reader
            command,
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=60,
            env={**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"},
            check=True,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("IFC inventory exceeded 60 seconds") from None
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"IFC inventory worker failed (exit {exc.returncode})") from None
    if len(result.stdout) > worker.MAX_REPORT + 2:
        raise ValueError("IFC inventory exceeds 16 MiB")
    try:
        report = schema.model_validate_json(result.stdout)
    except ValidationError:
        try:
            failure = json.loads(result.stdout)
        except (ValueError, RecursionError):
            failure = None
        if isinstance(failure, dict) and isinstance(failure.get("error"), str):
            raise ValueError(failure["error"]) from None
        raise ValueError("Invalid IFC inventory worker result") from None
    if report.source_sha256 != hashlib.sha256(data).hexdigest():
        raise ValueError("IFC inventory source mismatch")
    return report


def inventory(source: Path) -> Inventory:
    return _read_model(source, Inventory, None)


def geometry_inventory(source: Path, transform: Matrix) -> GeometryInventory:
    return _read_model(source, GeometryInventory, transform)
