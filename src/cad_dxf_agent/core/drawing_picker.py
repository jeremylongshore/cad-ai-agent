"""Hit-test native planar drawing strokes for interactive entity selection."""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence

from ezdxf.math import (
    BoundingBox2d,
    ConstructionArc,
    ConstructionCircle,
    ConstructionLine,
    Vec2,
    arc_angle_span_deg,
    bulge_to_arc,
)
from rtree.index import Index

from ..models.cad_schema import EntityRef, GeometryKind
from .polyline_geometry import polyline_segments

Stroke = ConstructionLine | ConstructionArc | ConstructionCircle


def _strokes(entity: EntityRef) -> Iterator[Stroke]:
    geom = entity.geometry
    if geom and geom.points:
        anchor = Vec2(geom.points[0].x, geom.points[0].y)
        if geom.kind in (GeometryKind.CIRCLE, GeometryKind.ARC) and geom.radius:
            if geom.kind == GeometryKind.ARC:
                start, end = geom.start_angle or 0.0, geom.end_angle or 0.0
                if arc_angle_span_deg(start, end) < 360:
                    yield ConstructionArc(anchor, geom.radius, start, end)
                    return
            yield ConstructionCircle(anchor, geom.radius)
            return
        if geom.kind in (GeometryKind.LINE, GeometryKind.POLYLINE) and len(geom.points) >= 2:
            bulges = entity.attributes.get("bulges", ())
            for first, last, bulge in polyline_segments(geom.points, bulges, geom.closed):
                a, b = Vec2(first.x, first.y), Vec2(last.x, last.y)
                if bulge and a != b:
                    center, start, end, radius = bulge_to_arc(a, b, bulge)
                    yield ConstructionArc(center, radius, math.degrees(start), math.degrees(end))
                else:
                    yield ConstructionLine(a, b)
            return
    if entity.insert_point is not None:
        point = Vec2(entity.insert_point.x, entity.insert_point.y)
        yield ConstructionLine(point, point)


def _distance(stroke: Stroke, point: Vec2) -> float:
    if isinstance(stroke, ConstructionLine):
        direction = stroke.end - stroke.start
        length2 = direction.dot(direction)
        t = max(0, min(1, (point - stroke.start).dot(direction) / length2)) if length2 else 0
        return float(point.distance(stroke.start + direction * t))
    offset = point - stroke.center
    if isinstance(stroke, ConstructionArc):
        angle = (offset.angle_deg - stroke.start_angle) % 360
        if angle > arc_angle_span_deg(stroke.start_angle, stroke.end_angle):
            return float(min(point.distance(stroke.start_point), point.distance(stroke.end_point)))
    return abs(float(offset.magnitude - stroke.radius))


class DrawingPicker:
    """Index each stroke once and return each matching entity at its closest distance."""

    def __init__(self, entities: Sequence[EntityRef]) -> None:
        self.entities = entities
        self._strokes: list[tuple[int, Stroke]] = []
        self._bounds: dict[str, BoundingBox2d] = {}
        entries = []
        for entity_index, entity in enumerate(entities):
            envelope = BoundingBox2d()
            for stroke in _strokes(entity):
                box = stroke.bounding_box
                envelope.extend((box.extmin, box.extmax))
                entries.append((len(self._strokes), (*box.extmin, *box.extmax), None))
                self._strokes.append((entity_index, stroke))
            if envelope.has_data:
                self._bounds[entity.handle] = envelope
        self._index = Index(entries) if entries else Index()

    def bounds(self, entity: EntityRef) -> BoundingBox2d | None:
        return self._bounds.get(entity.handle)

    def near(
        self, x: float, y: float, radius: float, limit: int, space: str | None = None
    ) -> list[tuple[EntityRef, float]]:
        point = Vec2(x, y)
        distances: dict[int, float] = {}
        for hit in self._index.intersection((x - radius, y - radius, x + radius, y + radius)):
            i, stroke = self._strokes[hit]
            if space is not None and self.entities[i].space.casefold() != space.casefold():
                continue
            distance = _distance(stroke, point)
            if distance <= radius and distance < distances.get(i, math.inf):
                distances[i] = distance
        ordered = sorted(distances, key=lambda i: (distances[i], i))
        return [(self.entities[i], distances[i]) for i in ordered[:limit]]
