"""Planar dimension geometry in DXF definition-point order."""

from __future__ import annotations

import math

from ezdxf.lldxf.const import DIM_ORDINATE, DIM_ORDINATE_TYPE
from ezdxf.math import Vec3

from ..models.dimensions import ArcCenter

ANGULAR = {2, 5}
CIRCULAR = {3, 4}
# Two-line angular DIMENSION stores the second pair in groups 15 and 10.
# Three-point angular stores ray ends in 13/14 and its vertex in 15.
LINE_POINTS = {
    0: ("defpoint2", "defpoint3"),
    1: ("defpoint2", "defpoint3"),
    2: ("defpoint2", "defpoint3", "defpoint4", "defpoint"),
    5: ("defpoint2", "defpoint3", "defpoint4"),
}
EPS = 1e-8


def _planar(points):
    if any(p.z != 0 or not all(map(math.isfinite, p)) for p in points):
        raise ValueError("requires finite zero-elevation XY points")


def linked_fields(kind: int, mask: int | None) -> list[str]:
    """Select the actual DIMASSOC slots, keeping unlinked points stationary."""
    # For ordinates group 14 is the leader end, never an association slot.
    fields = ("defpoint", "defpoint2") if kind == DIM_ORDINATE else LINE_POINTS.get(kind, ())
    if kind in (0, 1, DIM_ORDINATE):
        if mask not in (1, 2, 3):
            return []
        return [key for i, key in enumerate(fields) if mask & (1 << i)]
    return list(fields)


def dimension_angle(dim) -> float:
    if dim.dimtype == DIM_ORDINATE:
        # Group 51 runs clockwise. Match the browser receipt's unsigned zero.
        return -float(dim.dxf.get("horizontal_direction", 0.0)) or 0.0
    return float(dim.dxf.get("angle", 0.0))


def ordinate_measurement(dim) -> float:
    origin, feature, leader = (dim.dxf.get(k) for k in ("defpoint", "defpoint2", "defpoint3"))
    if origin is None or feature is None or leader is None:
        raise ValueError("missing ordinate definition point")
    _planar((origin, feature, leader))
    angle = dimension_angle(dim)
    if not math.isfinite(angle):
        raise ValueError("invalid ordinate frame")
    axis = Vec3.from_deg_angle(angle)
    if not dim.dxf.dimtype & DIM_ORDINATE_TYPE:
        axis = axis.orthogonal()
    if abs((leader - feature).dot(axis.orthogonal())) <= EPS:
        raise ValueError("collapsed ordinate leader")
    # A feature on the datum axis legitimately reads zero.
    return abs(float((feature - origin).dot(axis)))


def update_ordinate(dim, mask, points):
    offset = dim.dxf.defpoint3 - dim.dxf.defpoint2
    for key, point in zip(linked_fields(dim.dimtype, mask), points, strict=True):
        dim.dxf.set(key, point)
    if mask & 2:
        dim.dxf.defpoint3 = dim.dxf.defpoint2 + offset
    return ordinate_measurement(dim)


def _rays(kind, points):
    """Resolve the two rays in the order used to draw the counterclockwise arc."""
    _planar(points)
    if kind == 2:
        a, b, c, d = points
        shared = [
            (u, v, x, y)
            for u, x in ((a, b), (b, a))
            for v, y in ((c, d), (d, c))
            if u.distance(v) <= EPS
        ]
        if len(shared) != 1:
            raise ValueError("angular LINEs must meet at exactly one endpoint")
        vertex, _, end, start = shared[0]
    else:
        start, end, vertex = points
    first, last = start - vertex, end - vertex
    if min(first.magnitude, last.magnitude) <= EPS:
        raise ValueError("collapsed angle leg")
    span = (last.angle - first.angle) % math.tau
    if abs(math.sin(span)) <= EPS:
        raise ValueError("collinear angle legs")
    return vertex, first.angle, span


def angular_geometry(dim):
    # get_measurement() can report the complementary sweep on a two-line
    # dimension. Check the actual sector against the point on the issued arc.
    points = [dim.dxf.get(key) for key in LINE_POINTS[dim.dimtype]]
    anchor = dim.dxf.get("defpoint5" if dim.dimtype == 2 else "defpoint")
    if anchor is None or any(p is None for p in points):
        raise ValueError("missing angular definition point")
    center, origin, span = _rays(dim.dimtype, points)
    _planar([anchor])
    vector = anchor - center
    offset = (vector.angle - origin) % math.tau
    if vector.magnitude <= EPS or not EPS < offset < span - EPS:
        raise ValueError("arc point does not identify the measured sector")
    return span, vector.magnitude, offset / span


def update_angle(dim, points):
    old, radius, fraction = angular_geometry(dim)
    center, origin, span = _rays(dim.dimtype, points)
    if (old > math.pi) != (span > math.pi):
        raise ValueError("angle would cross between ordinary and reflex sectors")
    for name, point in zip(LINE_POINTS[dim.dimtype], points, strict=True):
        dim.dxf.set(name, point)
    anchor = center + Vec3.from_angle(origin + fraction * span, radius)
    dim.dxf.set("defpoint5" if dim.dimtype == 2 else "defpoint", anchor)
    return span


def spoke(dim):
    anchor = dim.dxf.get("defpoint")
    rim = dim.dxf.get("defpoint4")
    if anchor is None or rim is None:
        raise ValueError("missing circular definition point")
    _planar([anchor, rim])
    center = anchor if dim.dimtype == 4 else anchor.lerp(rim)
    if center.distance(rim) <= EPS:
        raise ValueError("collapsed dimension spoke")
    return center, rim - center


def arc_limits(arc) -> ArcCenter:
    dxf = arc.dxf
    _planar([dxf.center])
    if not all(math.isfinite(v) for v in (dxf.start_angle, dxf.end_angle, dxf.radius)):
        raise ValueError("invalid arc geometry")
    pick = ArcCenter(handle=dxf.handle, start_angle=dxf.start_angle, end_angle=dxf.end_angle)
    if not EPS < abs(dxf.end_angle - dxf.start_angle) < 360 - EPS or dxf.radius <= EPS:
        raise ValueError("collapsed or full-circle arc")
    return pick


def check_arc_rim(pick: ArcCenter, direction: Vec3, diameter: bool) -> None:
    # The diameter has two arrowheads. Both must point at the visible sweep.
    for arm in (direction, -direction) if diameter else (direction,):
        offset = (arm.angle_deg - pick.start_angle) % 360
        if pick.sweep + EPS < offset < 360 - EPS:
            raise ValueError("dimension point outside the ARC sweep")


def update_circle(dim, circle, pick):
    _, direction = spoke(dim)
    center = circle.dxf.center
    radius = circle.dxf.radius
    _planar([center])
    if circle.dxf.extrusion != Vec3(0, 0, 1) or radius <= EPS or not math.isfinite(radius):
        raise ValueError("invalid planar circle")
    if isinstance(pick, ArcCenter):
        current = arc_limits(circle)
        if not math.isclose(current.sweep, pick.sweep, abs_tol=EPS, rel_tol=0):
            raise ValueError("ARC sweep changed. Review the dimension after trimming")
        turn = math.remainder(current.start_angle - pick.start_angle, 360)
        direction = direction.rotate_deg(turn)
        check_arc_rim(current, direction, dim.dimtype == 3)
    arm = direction.normalize(radius)
    dim.dxf.defpoint = center if dim.dimtype == 4 else center - arm
    dim.dxf.defpoint4 = center + arm
    return radius if dim.dimtype == 4 else 2 * radius


def native_measurement(dim) -> float:
    """Group 42 stores angular measurements in radians."""
    if dim.dimtype in ANGULAR:
        return float(angular_geometry(dim)[0])
    if dim.dimtype == DIM_ORDINATE:
        return ordinate_measurement(dim)
    return float(dim.get_measurement())
