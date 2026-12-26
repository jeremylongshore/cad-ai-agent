"""Read-only drawing-set path evidence, qualified by placement and layout."""

from typing import Literal

from pydantic import FiniteFloat

from .coordination import DxfSource
from .xrefs import XYZ, Record, ReferenceReport


class PlacedPath(Record):
    owner: str
    source: DxfSource
    layer: str
    entity: str
    points: tuple[XYZ, ...]
    length: FiniteFloat | None
    exception: str | None = None


class LayoutPaths(Record):
    layout: str
    unit: str
    paths: tuple[PlacedPath, ...]
    annotations: dict[str, int]
    layer_lengths: dict[str, FiniteFloat]
    measured_length: FiniteFloat
    complete: bool


class Scene(Record):
    links: ReferenceReport
    layouts: tuple[LayoutPaths, ...]


class PathChange(Record):
    status: Literal["added", "removed", "modified", "unverified"]
    before: int | None
    after: int | None


class LayoutChange(Record):
    layout: str
    paths: tuple[PathChange, ...]
    length_delta: FiniteFloat | None


class GeometryReport(Record):
    schema_version: Literal[1] = 1
    kind: Literal["xref_geometry"] = "xref_geometry"
    original: Scene
    revision: Scene | None
    changed_sources: tuple[str, ...]
    changes: tuple[LayoutChange, ...]
    complete: bool
