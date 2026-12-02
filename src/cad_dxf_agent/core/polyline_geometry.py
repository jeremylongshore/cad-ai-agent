"""Planar measurements for native DXF lightweight polylines with circular segments."""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence

from ..models.cad_schema import Point2D


def polyline_segments(
    points: Sequence[Point2D], bulges: Sequence[float], closed: bool
) -> Iterator[tuple[Point2D, Point2D, float]]:
    if len(points) < 2:
        return
    count = len(points) if closed else len(points) - 1
    for i in range(count):
        yield points[i], points[(i + 1) % len(points)], bulges[i] if i < len(bulges) else 0.0


def _segment_length(chord: float, bulge: float) -> float:
    if not bulge:
        return chord
    # R * sweep, evaluated without constructing a remote center for shallow arcs.
    angle = math.atan(bulge)
    return chord * (angle / bulge + angle * bulge)


def polyline_length(points: Sequence[Point2D], bulges: Sequence[float], closed: bool) -> float:
    return math.fsum(
        _segment_length(math.hypot(b.x - a.x, b.y - a.y), bulge)
        for a, b, bulge in polyline_segments(points, bulges, closed)
    )


def _segment_area(chord: float, bulge: float) -> float:
    """Signed area between the circular arc and its chord."""
    sweep = 4 * math.atan(bulge)
    length = _segment_length(chord, bulge)
    if abs(sweep) < 0.01:
        # Series for (sweep - sin(sweep)) / (2 * sweep**2) near zero.
        return length**2 * sweep / 12 * (1 - sweep**2 / 20 + sweep**4 / 840)
    return (length / sweep) ** 2 * (sweep - math.sin(sweep)) / 2


def polyline_area(points: Sequence[Point2D], bulges: Sequence[float], closed: bool) -> float:
    """Area of the ring. Inferred closure joins open endpoints with a straight chord."""
    # Translating before the shoelace sum avoids cancellation at survey coordinates.
    origin = points[0]
    terms = []
    for a, b, bulge in polyline_segments(points, bulges, closed):
        terms.append(
            ((a.x - origin.x) * (b.y - origin.y) - (b.x - origin.x) * (a.y - origin.y)) / 2
        )
        if bulge:
            terms.append(_segment_area(math.hypot(b.x - a.x, b.y - a.y), bulge))
    return abs(math.fsum(terms))


def polyline_boundary(
    points: Sequence[Point2D], bulges: Sequence[float], closed: bool
) -> list[Point2D]:
    """Sample arcs for display and centroid calculation. Retain exact source endpoints."""
    if len(points) < 2:
        return list(points)
    boundary = []
    for a, b, bulge in polyline_segments(points, bulges, closed):
        boundary.append(a)
        dx, dy = b.x - a.x, b.y - a.y
        if not bulge or not (dx or dy):
            continue
        sweep = 4 * math.atan(bulge)
        steps = max(2, math.ceil(abs(sweep) / math.radians(2)))
        # Work in the local chord basis. Factoring sin(half) keeps shallow arcs stable.
        for i in range(1, steps):
            half = (i / steps) * sweep / 2
            sine = math.sin(half)
            fraction = (sine / bulge + sine * bulge) / 2
            along = fraction * math.cos(half - sweep / 2)
            normal = fraction * math.sin(half - sweep / 2)
            boundary.append(
                Point2D(x=a.x + dx * along - dy * normal, y=a.y + dy * along + dx * normal, z=a.z)
            )
    if points and not closed:
        boundary.append(points[-1])
    if closed and len(boundary) > 1 and boundary[-1] == boundary[0]:
        boundary.pop()
    return boundary
