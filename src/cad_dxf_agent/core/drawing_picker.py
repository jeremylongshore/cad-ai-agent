"""Hit-test native planar drawing strokes for interactive entity selection."""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence

from ezdxf.math import (
    OCS,
    BoundingBox2d,
    ConstructionArc,
    ConstructionCircle,
    ConstructionLine,
    Vec2,
    Vec3,
    arc_angle_span_deg,
    arc_angle_span_rad,
    bulge_to_arc,
)
from rtree.index import Index

from ..models.cad_schema import EntityRef, GeometryKind
from .polyline_geometry import polyline_segments
from .projected_curve import ProjectedArc

Stroke = ConstructionLine | ConstructionArc | ConstructionCircle | ProjectedArc


def _circular_stroke(
    center: Vec2, radius: float, start: float, sweep: float, plane: OCS | None, elevation: float
) -> Stroke:
    if plane is not None:
        center = Vec2(plane.to_wcs(Vec3(center.x, center.y, elevation)))
        if plane.uz.x or plane.uz.y:
            return ProjectedArc(
                center, Vec2(plane.ux) * radius, Vec2(plane.uy) * radius, start, sweep
            )
        # A -Z circle maps local X to -X and reverses the sweep direction.
        if plane.uz.z < 0:
            start = math.pi - (start + sweep)
    if sweep == math.tau:
        return ConstructionCircle(center, radius)
    return ConstructionArc(center, radius, math.degrees(start), math.degrees(start + sweep))


def projected_strokes(entity: EntityRef) -> Iterator[Stroke]:
    geom = entity.geometry
    attrs = entity.attributes
    if geom and geom.points:
        first_point = geom.points[0]
        anchor = Vec2(first_point.x, first_point.y)
        if geom.kind == GeometryKind.LINE and len(geom.points) == 2:
            endpoint = geom.points[1]
            yield ConstructionLine(anchor, Vec2(endpoint.x, endpoint.y))
            return
        if geom.kind in (GeometryKind.CIRCLE, GeometryKind.ARC) and geom.radius:
            plane = OCS(attrs["curve_normal"]) if "curve_normal" in attrs else None
            start = math.radians(geom.start_angle or 0.0)
            sweep = (
                math.tau
                if geom.kind == GeometryKind.CIRCLE
                else math.radians(
                    arc_angle_span_deg(geom.start_angle or 0.0, geom.end_angle or 0.0)
                )
            )
            yield _circular_stroke(anchor, geom.radius, start, sweep, plane, first_point.z or 0)
            return
        if geom.kind == GeometryKind.ELLIPSE and geom.major_axis and geom.ratio:
            major = Vec3(geom.major_axis)
            normal = Vec3(attrs.get("curve_normal", (0, 0, 1)))
            minor = normal.cross(major)
            if minor.magnitude:
                minor = minor.normalize(major.magnitude * geom.ratio)
                start = attrs.get("start_param", 0.0)
                end = attrs.get("end_param", math.tau)
                yield ProjectedArc(
                    anchor, Vec2(major), Vec2(minor), start, arc_angle_span_rad(start, end)
                )
                return
        if geom.kind in (GeometryKind.LINE, GeometryKind.POLYLINE) and len(geom.points) >= 2:
            bulges = attrs.get("bulges", ())
            normal_value = attrs.get("lwpolyline_normal") or attrs.get("polyline_normal")
            plane = OCS(normal_value) if normal_value else None
            elevation = attrs.get("polyline_elevation", first_point.z or 0)
            for first, last, bulge in polyline_segments(geom.points, bulges, geom.closed):
                a, b = Vec2(first.x, first.y), Vec2(last.x, last.y)
                if bulge and a != b:
                    center, start, end, radius = bulge_to_arc(a, b, bulge)
                    yield _circular_stroke(
                        center, radius, start, arc_angle_span_rad(start, end), plane, elevation
                    )
                else:
                    if plane is not None:
                        a = Vec2(plane.to_wcs(Vec3(a.x, a.y, elevation)))
                        b = Vec2(plane.to_wcs(Vec3(b.x, b.y, elevation)))
                    yield ConstructionLine(a, b)
            return
    if point := entity.world_insert_point:
        anchor = Vec2(point.x, point.y)
        yield ConstructionLine(anchor, anchor)


def _distance(stroke: Stroke, point: Vec2) -> float:
    if isinstance(stroke, ProjectedArc):
        return stroke.distance(point)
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
            for stroke in projected_strokes(entity):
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
        # Trigonometric extrema and a queried native endpoint can differ by a few
        # floating-point units. Keep boundary picks even at zero search radius.
        roundoff = 4 * math.ulp(max(abs(x), abs(y), radius, 1.0))
        reach = radius + roundoff
        for hit in self._index.intersection((x - reach, y - reach, x + reach, y + reach)):
            i, stroke = self._strokes[hit]
            if space is not None and self.entities[i].space.casefold() != space.casefold():
                continue
            distance = _distance(stroke, point)
            if distance <= roundoff:
                distance = 0.0
            if distance <= reach and distance < distances.get(i, math.inf):
                distances[i] = distance
        ordered = sorted(distances, key=lambda i: (distances[i], i))
        return [(self.entities[i], distances[i]) for i in ordered[:limit]]
