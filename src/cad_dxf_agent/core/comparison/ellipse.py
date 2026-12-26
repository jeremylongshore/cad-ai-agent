"""Native DXF ellipse geometry in world coordinates."""

from __future__ import annotations

import math

from ezdxf.entities.ellipse import MAX_RATIO, MIN_RATIO
from ezdxf.math import Vec3, arc_angle_span_rad

SHAPE_FIELDS = ("major_axis", "extrusion", "ratio", "start_param", "end_param")


def ellipse_center(point: dict) -> Vec3:
    center = Vec3(point["x"], point["y"], point.get("z") or 0.0)
    if not all(math.isfinite(v) for v in center):
        raise ValueError("An ellipse needs a finite center.")
    return center


def ellipse_shape(attributes: dict) -> dict:
    axis = Vec3(attributes["major_axis"])
    normal = Vec3(attributes.get("extrusion", (0, 0, 1)))
    ratio = float(attributes["ratio"])
    start = float(attributes.get("start_param", 0.0))
    end = float(attributes.get("end_param", math.tau))
    if not all(math.isfinite(v) for v in (*axis, *normal, start, end)):
        raise ValueError("Ellipse axes and sweep parameters must be finite.")
    if axis.is_null or normal.is_null:
        raise ValueError("An ellipse needs a nonzero major axis and plane normal.")
    normal = normal.normalize()
    if abs(axis.normalize().dot(normal)) > 1e-9:
        raise ValueError("The ellipse major axis must lie in its plane.")
    if not MIN_RATIO <= abs(ratio) <= MAX_RATIO:
        raise ValueError(
            f"Ellipse axis ratio magnitude must be between {MIN_RATIO} and {MAX_RATIO}."
        )
    return dict(major_axis=axis, extrusion=normal, ratio=ratio, start_param=start, end_param=end)


def ellipse_fingerprint(attributes: dict) -> tuple:
    """Identify coincident curves even if their native parameter origins differ."""
    axis = Vec3(attributes["major_axis"])
    normal = Vec3(attributes.get("extrusion", (0, 0, 1)))
    ratio = attributes["ratio"]
    start = attributes.get("start_param", 0.0)
    span = arc_angle_span_rad(start, attributes.get("end_param", math.tau))
    values = [*normal, axis.magnitude, span]
    if abs(ratio) != 1:
        # The outer product identifies the axis regardless of its native sign.
        values.extend(axis[i] * axis[j] for i in range(3) for j in range(i, 3))
    if not math.isclose(span, math.tau, abs_tol=1e-9):
        # Relative start point in world coordinates disambiguates partial sweeps.
        values.extend(axis * math.cos(start) + normal.cross(axis) * (abs(ratio) * math.sin(start)))
    return (float(f"{ratio:.9g}"), *(round(float(v), 6) or 0.0 for v in values))
