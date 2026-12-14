"""Intersect native XY strokes and insertion points with a registered comment."""

from __future__ import annotations

import math
from typing import Literal

from ezdxf.document import Drawing
from ezdxf.lldxf.const import DXFError
from ezdxf.math import ConstructionArc, ConstructionLine, Vec2, arc_angle_span_deg
from pydantic import BaseModel
from shapely.errors import GEOSException
from shapely.geometry import LineString, Point, Polygon

from ..models.pdf_page import Point as Coordinate
from .drawing_picker import Stroke, projected_strokes
from .dxf_reader import read_entity_ref
from .projected_curve import ProjectedArc


class FootprintTarget(BaseModel):
    handle: str
    entity_type: str
    layer: str
    locked_layer: bool
    matched_by: Literal["stroke", "insertion_point"]
    label: str | None = None


class _Footprint:
    def __init__(self, corners: tuple[Coordinate, ...]):
        self.polygon = Polygon(corners)
        self.bounds = self.polygon.bounds
        points = [Vec2(p) for p in corners]
        self.edges = list(zip(points, points[1:] + points[:1], strict=True))
        # Allow only floating-point roundoff at the boundary, including survey offsets.
        self.epsilon = 8 * max(math.ulp(v) for p in corners for v in p)

    def covers(self, p: Vec2) -> bool:
        return bool(self.polygon.distance(Point(p.x, p.y)) <= self.epsilon)

    def crosses(self, stroke: Stroke) -> bool:
        bounds = stroke.bounding_box
        left, bottom, right, top = self.bounds
        eps = self.epsilon
        if (
            bounds.extmin.x > right + eps
            or bounds.extmax.x < left - eps
            or bounds.extmin.y > top + eps
            or bounds.extmax.y < bottom - eps
        ):
            return False
        if isinstance(stroke, ConstructionLine):
            if stroke.start == stroke.end:
                return self.covers(stroke.start)
            return bool(
                self.polygon.distance(LineString([tuple(stroke.start), tuple(stroke.end)])) <= eps
            )
        if isinstance(stroke, ProjectedArc):
            curve = stroke
        else:
            start, sweep = 0.0, math.tau
            if isinstance(stroke, ConstructionArc):
                start = math.radians(stroke.start_angle)
                sweep = math.radians(arc_angle_span_deg(stroke.start_angle, stroke.end_angle))
            curve = ProjectedArc(
                stroke.center, Vec2(stroke.radius, 0), Vec2(0, stroke.radius), start, sweep
            )
        u, v = curve.cosine_axis, curve.sine_axis
        start_point = curve.center + u * math.cos(curve.start) + v * math.sin(curve.start)
        if self.covers(start_point):
            return True
        for a, b in self.edges:
            edge = b - a
            # Solve n·(center + u cos(t) + v sin(t) - a) = 0 on the finite edge.
            tangent = edge.normalize()
            normal = tangent.orthogonal()
            x, y = normal.dot(u), normal.dot(v)
            amplitude = math.hypot(x, y)
            offset = normal.dot(a - curve.center)
            if not amplitude or abs(offset) > amplitude + eps:
                continue
            phase = math.atan2(y, x)
            delta = math.acos(max(-1.0, min(1.0, offset / amplitude)))
            for angle in (phase + delta, phase - delta):
                if (angle - curve.start) % math.tau > curve.sweep + 1e-12:
                    continue
                along = tangent.dot(curve.center - a + u * math.cos(angle) + v * math.sin(angle))
                if -eps <= along <= edge.magnitude + eps:
                    return True
        return False


def _candidate(doc, entity, footprint, anchor_only, locked) -> FootprintTarget | None:
    ref = read_entity_ref(doc, entity.dxf.handle)
    if ref is None:
        return None
    if anchor_only:
        anchor = ref.world_insert_point
        if not anchor or not footprint.covers(Vec2(anchor.x, anchor.y)):
            return None
    elif ref.geometry is None or not any(footprint.crosses(s) for s in projected_strokes(ref)):
        return None
    return FootprintTarget(
        handle=ref.handle,
        entity_type=entity.dxftype(),
        layer=ref.layer,
        locked_layer=locked,
        matched_by="insertion_point" if anchor_only else "stroke",
        label=ref.text_content or ref.block_name,
    )


def footprint_targets(
    doc: Drawing, corners: tuple[Coordinate, ...]
) -> tuple[list[FootprintTarget], list[str]]:
    footprint = _Footprint(corners)
    result = []
    unreadable = []
    anchors = {"TEXT", "MTEXT", "INSERT"}
    outlines = {"LINE", "CIRCLE", "ARC", "ELLIPSE", "LWPOLYLINE", "POLYLINE"}
    for entity in doc.modelspace():
        kind = entity.dxftype()
        if kind not in anchors and kind not in outlines:
            continue
        if kind == "POLYLINE" and entity.dxf.flags & (2 | 4 | 16 | 64):
            continue  # Curve-fit, spline-fit, and mesh vertices do not describe the drawn stroke.
        layer = doc.layers.get(entity.dxf.layer) if entity.dxf.layer in doc.layers else None
        if entity.dxf.invisible or (layer and (layer.is_off() or layer.is_frozen())):
            continue
        try:
            match = _candidate(
                doc, entity, footprint, kind in anchors, bool(layer and layer.is_locked())
            )
        except (DXFError, ValueError, ArithmeticError, GEOSException):
            unreadable.append(entity.dxf.handle)
            continue
        if match:
            result.append(match)
    return sorted(result, key=lambda t: int(t.handle, 16)), sorted(
        unreadable, key=lambda h: int(h, 16)
    )
