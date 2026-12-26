"""Measure placed native paths independently of their sampled plan previews."""

from __future__ import annotations

import math

from ezdxf.entities import Arc, Circle, DXFGraphic, Ellipse, Line, LWPolyline, Polyline, Spline
from ezdxf.math import ConstructionEllipse, Matrix44, Vec3

from ..models.cad_schema import EntityGeometry, EntityRef, EntityType, GeometryKind, Point2D
from .ellipse_geometry import ellipse_length
from .review import ReviewError
from .spline_geometry import spline_length


def _conic(entity: Circle | Ellipse, transform: Matrix44) -> tuple[list[Vec3], float]:
    if isinstance(entity, Ellipse):
        curve = entity.construction_tool()
    else:
        dxf = entity.dxf
        curve = ConstructionEllipse.from_arc(
            dxf.center,
            dxf.radius,
            dxf.extrusion,
            dxf.start_angle if isinstance(entity, Arc) else 0,
            dxf.end_angle if isinstance(entity, Arc) else 360,
        )
    if curve.param_span <= 0:
        raise ValueError("Empty curve")
    # Sample in native parameter order so a mirrored partial arc keeps its endpoints.
    steps = max(4, math.ceil(curve.param_span * 48 / math.tau))
    points = list(transform.transform_vertices(curve.vertices(curve.params(steps + 1))))
    curve.transform(transform)
    length = ellipse_length(curve.major_axis.xyz, curve.ratio, curve.start_param, curve.end_param)
    return points, length


def _spline(entity: Spline, transform: Matrix44) -> tuple[list[Vec3], float]:
    if not 1 <= len(entity.control_points) <= 20000:
        raise ValueError("Missing or excessive spline controls")
    controls = [
        Point2D(x=p.x, y=p.y, z=p.z) for p in transform.transform_vertices(entity.control_points)
    ]
    ref = EntityRef(
        handle=entity.dxf.handle,
        entity_type=EntityType.SPLINE,
        layer=entity.dxf.layer,
        geometry=EntityGeometry(kind=GeometryKind.SPLINE, points=controls),
        attributes={
            "spline_degree": entity.dxf.degree,
            "spline_flags": entity.dxf.flags,
            "spline_knots": list(entity.knots),
            "spline_weights": list(entity.weights),
        },
    )
    length = spline_length(ref, 1e-6)
    if length is None:
        raise ValueError("Unverified spline")
    return list(transform.transform_vertices(entity.construction_tool().approximate(96))), length


def _piece(entity: DXFGraphic, transform: Matrix44) -> tuple[list[Vec3], float]:
    if isinstance(entity, Line):
        a = transform.transform(entity.dxf.start)
        b = transform.transform(entity.dxf.end)
        return [a, b], a.distance(b)
    if isinstance(entity, Circle | Ellipse):
        return _conic(entity, transform)
    if isinstance(entity, Spline):
        return _spline(entity, transform)
    raise ValueError("Unsupported path")


def measure_path(entity: DXFGraphic, transform: Matrix44, budget: int) -> tuple[list[Vec3], float]:
    if not isinstance(entity, LWPolyline | Polyline):
        return _piece(entity, transform)
    if isinstance(entity, Polyline) and entity.dxf.flags & (2 | 4 | 16 | 64):
        raise ValueError("Fitted or mesh polyline")
    count = len(entity) if isinstance(entity, LWPolyline) else len(entity.vertices)
    if count > budget:
        raise ReviewError("limit", "Drawing set has too many path vertices.")
    points: list[Vec3] = []
    lengths: list[float] = []
    for index, segment in enumerate(entity.virtual_entities()):
        vertices, length = _piece(segment, transform)
        if isinstance(segment, Arc):
            # ezdxf always emits counterclockwise arcs, even for negative bulges.
            bulge = (
                entity[index][4]
                if isinstance(entity, LWPolyline)
                else entity.vertices[index].dxf.bulge
            )
            if bulge < 0:
                vertices.reverse()
        if points and not vertices[0].isclose(points[-1], rel_tol=0, abs_tol=1e-8):
            raise ValueError("Discontinuous path")
        points.extend(vertices[1:] if points else vertices)
        if len(points) > budget:
            raise ReviewError("limit", "Drawing set has too many path vertices.")
        lengths.append(length)
    if not lengths:
        raise ValueError("Empty polyline")
    return points, math.fsum(lengths)
