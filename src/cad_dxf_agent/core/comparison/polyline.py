"""Reconstruct DXF polyline vertices without dropping segment data."""

from __future__ import annotations

import math
from typing import Any

from ezdxf.entities import LWPolyline
from ezdxf.math import OCS, Vec3

from ..classic_polyline import vertex_handles


def active_segments(attributes: dict[str, Any]) -> tuple[tuple[float, ...], ...]:
    """Segment shape used for matching; the open path's last vertex has no edge."""
    shape = attributes.get("vertex_shape", ())
    if not attributes.get("closed"):
        shape = shape[:-1]
    rounded = tuple(tuple(round(float(v), 9) for v in vertex) for vertex in shape)
    return rounded if any(any(vertex) for vertex in rounded) else ()


def native_polyline(
    points: list[dict[str, float]],
    attributes: dict[str, Any],
    existing: LWPolyline | None = None,
) -> tuple[list[tuple[float, ...]], dict[str, Any], bool]:
    """Prepare the native write completely before modifying the document.

    Legacy point-only operations inherit existing segment data by vertex index.
    New operations carry the target segment data, including explicit straight edges.
    """
    segments = attributes.get("vertex_shape")
    if segments and len(segments) != len(points):
        raise ValueError("LWPOLYLINE segment data must match its vertex count")
    if segments is None:
        segments = existing.get_points("seb") if existing is not None else []
    dxf: dict[str, Any] = {}
    plane = None
    if "extrusion" in attributes:
        normal = Vec3(attributes["extrusion"])
        if not all(map(math.isfinite, normal)) or normal.is_null:
            raise ValueError("LWPOLYLINE extrusion must be a finite nonzero vector")
        dxf["extrusion"] = normal.normalize()
        plane = OCS(normal)
    vertices = []
    elevations = []
    for i, p in enumerate(points):
        x, y, z = p["x"], p["y"], p.get("z")
        if plane is not None and plane.transform:
            x, y, z = plane.from_wcs((x, y, z or 0.0))
        segment = segments[i] if i < len(segments) else (0, 0, 0)
        start_width, end_width, bulge = segment
        vertex = tuple(float(v) for v in (x, y, start_width, end_width, bulge))
        if not all(map(math.isfinite, vertex)):
            raise ValueError("LWPOLYLINE vertices and segment data must be finite")
        if vertex[2] < 0 or vertex[3] < 0:
            raise ValueError("LWPOLYLINE segment widths must be nonnegative")
        vertices.append(vertex)
        if z is not None:
            elevations.append(float(z))
    if elevations:
        if not all(map(math.isfinite, elevations)):
            raise ValueError("LWPOLYLINE elevation must be finite")
        if not all(math.isclose(z, elevations[0], rel_tol=0, abs_tol=1e-8) for z in elevations):
            raise ValueError("LWPOLYLINE vertices cannot carry different elevations")
        dxf["elevation"] = elevations[0]
    if "const_width" in attributes:
        width = float(attributes["const_width"])
        if not math.isfinite(width) or width < 0:
            raise ValueError("LWPOLYLINE constant width must be finite and nonnegative")
        dxf["const_width"] = width
    closed = attributes.get("closed", existing.closed if existing is not None else False)
    if not isinstance(closed, bool):
        raise ValueError("LWPOLYLINE closure must be a boolean")
    return vertices, dxf, closed


def classic_geometry(points, attributes):
    """Restore world points to OCS and preserve the two default widths separately."""
    if attributes.get("classic_2d") is not True or len(points) < 2:
        raise ValueError("Expected an ordinary 2D POLYLINE revision")
    if (
        len(attributes.get("vertex_shape", ())) != len(points)
        or "closed" not in attributes
        or "extrusion" not in attributes
        or "const_width" in attributes
    ):
        raise ValueError("Incomplete or inconsistent POLYLINE segment or plane data")
    vertices, attrs, closed = native_polyline(points, attributes)
    elevation = attrs.pop("elevation", 0.0)
    attrs["elevation"] = Vec3(0, 0, elevation)
    for key in ("default_start_width", "default_end_width"):
        width = float(attributes[key])
        if not math.isfinite(width) or width < 0:
            raise ValueError("Invalid POLYLINE default width")
        attrs[key] = width
    return vertices, attrs, closed


def update_classic(path, points, attributes):
    """Modify existing VERTEX records in order. Never recreate the chain."""
    handles = vertex_handles(path)
    if len(points) != len(handles):
        raise ValueError("Changing the POLYLINE vertex count requires manual review")
    vertices, attrs, closed = classic_geometry(points, attributes)
    path.update_dxf_attribs(attrs)
    path.close(closed)
    for vertex, (x, y, start, end, bulge) in zip(path.vertices, vertices, strict=True):
        vertex.dxf.location = (x, y, 0)
        vertex.dxf.start_width = start
        vertex.dxf.end_width = end
        vertex.dxf.bulge = bulge
