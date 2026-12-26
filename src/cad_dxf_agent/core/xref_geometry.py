"""Read, measure and compare drawing sets without importing foreign edit handles."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Literal

import ezdxf
from ezdxf.entities import Insert
from ezdxf.layouts import BaseLayout

from ..models.coordination import DxfSource
from ..models.xref_geometry import (
    GeometryReport,
    LayoutChange,
    LayoutPaths,
    PathChange,
    PlacedPath,
    Scene,
)
from .review import MAX_EVIDENCE, ReviewError, ReviewRequest, operation
from .xref_graph import Placement, XrefRequest, resolve_xrefs
from .xref_paths import measure_path

MAX_ENTITIES = 100_000
MAX_POINTS = 150_000
_ANNOTATIONS = {
    "TEXT",
    "MTEXT",
    "ATTDEF",
    "DIMENSION",
    "LEADER",
    "MLEADER",
    "MULTILEADER",
    "VIEWPORT",
    "POINT",
    "HATCH",
    "SOLID",
    "TRACE",
    "3DFACE",
    "WIPEOUT",
    "IMAGE",
}


class GeometryRequest(ReviewRequest):
    kind: Literal["xref_geometry"] = "xref_geometry"
    original: XrefRequest
    revision: XrefRequest | None = None


class _Collector:
    def __init__(self) -> None:
        self.paths: dict[str, list[PlacedPath]] = defaultdict(list)
        self.annotations: dict[str, Counter[str]] = defaultdict(Counter)
        self.remaining = MAX_POINTS
        self.entities = MAX_ENTITIES
        self.size = 0

    def visit(self, frame: Placement, space: BaseLayout) -> None:
        rows = self.paths[frame.host_layout]
        drawing = frame.source.drawing
        for entity in space:
            self.entities -= 1
            if self.entities < 0:
                raise ReviewError("limit", "Drawing set has too many placed entities.")
            if isinstance(entity, Insert):
                continue
            kind = entity.dxftype()
            if kind in _ANNOTATIONS:
                self.annotations[frame.host_layout][kind] += 1
                continue
            reason = None
            length: float | None
            try:
                points, length = measure_path(entity, frame.transform, self.remaining)
                self.remaining -= len(points)
                if self.remaining < 0:
                    raise ReviewError("limit", "Drawing set has too many path vertices.")
                if not math.isfinite(length) or length <= 0:
                    raise ValueError("Invalid path length")
            except ReviewError:
                raise
            except (ValueError, TypeError, ArithmeticError, IndexError, ezdxf.DXFError):
                points, length, reason = [], None, "unsupported_or_invalid_path"
            item = PlacedPath(
                owner=drawing.path,
                source=DxfSource(
                    kind="dxf",
                    source_sha256=drawing.sha256,
                    layout=frame.layout,
                    handle=entity.dxf.handle,
                    instance_path=frame.instance,
                ),
                layer=entity.dxf.layer,
                entity=kind,
                points=tuple(p.xyz for p in points),
                length=length,
                exception=reason,
            )
            self.size += len(item.model_dump_json().encode())
            if self.size > MAX_EVIDENCE:
                raise ReviewError("limit", "Placed path evidence exceeds the report limit.")
            rows.append(item)

    def scene(self, request: XrefRequest) -> Scene:
        links = resolve_xrefs(request, visitor=self.visit)
        layouts = []
        for name, rows in self.paths.items():
            unit = links.drawings[0].units if name.lower() == "model" else "layout units"
            layers: dict[str, list[float]] = defaultdict(list)
            for row in rows:
                if row.length is not None:
                    layers[row.layer].append(row.length)
            layouts.append(
                LayoutPaths(
                    layout=name,
                    unit=unit,
                    paths=tuple(rows),
                    annotations=dict(self.annotations[name]),
                    layer_lengths={key: math.fsum(values) for key, values in layers.items()},
                    measured_length=math.fsum(v for values in layers.values() for v in values),
                    complete=(
                        name not in links.quantity_gaps
                        and not any(row.exception for row in rows)
                        and not (rows and unit == "unitless")
                    ),
                )
            )
        return Scene(links=links, layouts=tuple(layouts))


def _index(layout: LayoutPaths | None) -> dict[tuple, int]:
    result: dict[tuple, int] = {}
    if layout:
        for i, row in enumerate(layout.paths):
            # Digests establish provenance. They change when any sibling is edited.
            chain = tuple((c.handle, c.row, c.column) for c in row.source.instance_path)
            key = (row.owner, chain, row.source.handle)
            if key in result:
                raise ValueError("Duplicate placed path identity.")
            result[key] = i
    return result


def _compare(name: str, before: LayoutPaths | None, after: LayoutPaths | None) -> LayoutChange:
    left, right = _index(before), _index(after)
    changes = []
    if before and after and before.unit != after.unit:
        raise ValueError("Use matching host drawing units for path comparison.")
    complete = all(side is None or side.complete for side in (before, after))
    for key in dict.fromkeys((*left, *right)):
        i, j = left.get(key), right.get(key)
        a = before.paths[i] if before is not None and i is not None else None
        b = after.paths[j] if after is not None and j is not None else None
        if a and b:
            if a.exception or b.exception:
                changes.append(PathChange(status="unverified", before=i, after=j))
            elif (a.entity, a.layer, a.points, a.length) != (b.entity, b.layer, b.points, b.length):
                changes.append(PathChange(status="modified", before=i, after=j))
        elif not complete:
            changes.append(PathChange(status="unverified", before=i, after=j))
        elif a:
            changes.append(PathChange(status="removed", before=i, after=None))
        else:
            changes.append(PathChange(status="added", before=None, after=j))
    delta = (after.measured_length if after else 0) - (before.measured_length if before else 0)
    return LayoutChange(layout=name, paths=tuple(changes), length_delta=delta if complete else None)


@operation
def review_geometry(request: GeometryRequest) -> GeometryReport:
    original = _Collector().scene(request.original)
    revision = _Collector().scene(request.revision) if request.revision else None
    changed: tuple[str, ...] = ()
    changes: tuple[LayoutChange, ...] = ()
    if revision:
        left = {layout.layout: layout for layout in original.layouts}
        right = {layout.layout: layout for layout in revision.layouts}
        changes = tuple(
            _compare(name, left.get(name), right.get(name))
            for name in dict.fromkeys((*left, *right))
        )
        old = {d.path: d.sha256 for d in original.links.drawings}
        new = {d.path: d.sha256 for d in revision.links.drawings}
        changed = tuple(sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k)))
    report = GeometryReport(
        original=original,
        revision=revision,
        changed_sources=changed,
        changes=changes,
        complete=all(
            layout.complete for scene in (original, revision) if scene for layout in scene.layouts
        ),
    )
    if len(report.model_dump_json(indent=2).encode()) + 1 > MAX_EVIDENCE:
        raise ReviewError("limit", "Geometry report exceeds the evidence limit.")
    return report
