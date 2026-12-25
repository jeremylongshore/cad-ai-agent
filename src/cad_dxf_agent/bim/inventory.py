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
from typing import Annotated, Literal, Self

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


def inventory(source: Path) -> Inventory:
    if find_spec("ifcopenshell") is None:
        raise ValueError("Install the optional BIM backend with pip install 'cad-dxf-agent[bim]'")
    if not stat.S_ISREG(source.stat().st_mode):
        raise ValueError("Expected a regular IFC file")
    with source.open("rb") as stream:
        data = stream.read(worker.MAX_INPUT + 1)
    if not data or len(data) > worker.MAX_INPUT:
        raise ValueError("Expected a non-empty IFC file up to 32 MiB")
    try:
        result = subprocess.run(  # noqa: S603 - fixed interpreter and packaged reader
            [sys.executable, "-I", worker.__file__],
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
        report = Inventory.model_validate_json(result.stdout)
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
