"""Prepare a display-only plan view for DXF clients with limited object-plane support."""

from __future__ import annotations

import io
import math
from pathlib import Path

import ezdxf
import numpy as np
from ezdxf.layouts import BaseLayout
from ezdxf.math import ConstructionArc, ConstructionCircle, ConstructionLine, Vec2

from ..models.cad_schema import DrawingContext, EntityRef
from .drawing_picker import projected_strokes
from .dxf_reader import read_entity_ref
from .projected_curve import ProjectedArc


def _needs_projection(entity: EntityRef) -> bool:
    attrs = entity.attributes
    normal = (
        attrs.get("curve_normal") or attrs.get("lwpolyline_normal") or attrs.get("polyline_normal")
    )
    return normal is not None and (bool(normal[0] or normal[1]) or entity.entity_type == "ELLIPSE")


def _draw_curve(layout: BaseLayout, curve: ProjectedArc, props: dict, modern: bool) -> None:
    u, v = curve.cosine_axis, curve.sine_axis
    axes, lengths, _ = np.linalg.svd([[u.x, v.x], [u.y, v.y]])
    direction = Vec2(*axes[:, 0])
    determinant = u.det(v)
    if determinant == 0:
        points = sorted(curve.extrema(), key=direction.dot)
        layout.add_line(points[0], points[-1], dxfattribs=props)
        return
    ratio = lengths[1] / lengths[0]
    if modern and ratio >= 1e-10:
        # Convert the two projected axes to DXF's principal axis and CCW parameters.
        phase = math.atan2(
            u.dot(direction.orthogonal()) / lengths[1], u.dot(direction) / lengths[0]
        )
        start = phase + curve.start if determinant > 0 else phase - curve.start - curve.sweep
        start %= math.tau
        if curve.sweep == math.tau:
            start, end = 0.0, math.tau
        else:
            end = (start + curve.sweep) % math.tau
        layout.add_ellipse(
            curve.center,
            direction * lengths[0],
            ratio,
            start,
            end,
            dxfattribs=props,
        )
        return
    # R12 has no ELLIPSE entity. Only this visual copy uses an angular tessellation.
    count = max(1, math.ceil(curve.sweep / math.radians(1)))
    vertices = []
    for i in range(count + 1):
        t = curve.start + curve.sweep * i / count
        vertices.append(curve.center + u * math.cos(t) + v * math.sin(t))
    layout.add_polyline2d(vertices, dxfattribs=props)


def projected_view(path: Path, context: DrawingContext | None = None) -> bytes | None:
    """Return a view copy if a top-level curve needs projection, otherwise serve the source."""
    if (
        context is not None
        and Path(context.file_path) == path
        and not any(_needs_projection(e) for e in context.entities)
    ):
        return None

    doc = ezdxf.readfile(path)
    changed = False
    for layout in doc.layouts:
        for native in list(layout.query("ARC CIRCLE ELLIPSE LWPOLYLINE POLYLINE")):
            normal = native.dxf.extrusion
            if not (normal.x or normal.y or (native.dxftype() == "ELLIPSE" and normal.z < 0)):
                continue
            ref = read_entity_ref(doc, native.dxf.handle)
            if ref is None or not _needs_projection(ref):
                continue
            props = native.graphic_properties()
            for stroke in projected_strokes(ref):
                if isinstance(stroke, ProjectedArc):
                    _draw_curve(layout, stroke, props, doc.dxfversion >= "AC1015")
                elif isinstance(stroke, ConstructionLine):
                    layout.add_line(stroke.start, stroke.end, dxfattribs=props)
                elif isinstance(stroke, ConstructionArc):
                    layout.add_arc(
                        stroke.center,
                        stroke.radius,
                        stroke.start_angle,
                        stroke.end_angle,
                        dxfattribs=props,
                    )
                elif isinstance(stroke, ConstructionCircle):
                    layout.add_circle(stroke.center, stroke.radius, dxfattribs=props)
            layout.delete_entity(native)
            changed = True
    if not changed:
        return None
    stream = io.StringIO()
    doc.write(stream)
    return doc.encode(stream.getvalue())
