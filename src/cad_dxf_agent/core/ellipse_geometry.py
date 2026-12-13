"""Physical length of a native DXF elliptical arc in its own plane."""

from __future__ import annotations

import math
from collections.abc import Sequence
from itertools import pairwise

from numpy.polynomial.legendre import leggauss

# Reuse the same eight-point Gauss-Legendre rule on every integration panel.
_nodes, _weights = leggauss(8)
_QUADRATURE = tuple(zip(_nodes.tolist(), _weights.tolist(), strict=True))


def ellipse_length(major_axis: Sequence[float], ratio: float, start: float, end: float) -> float:
    radius = math.hypot(*major_axis)
    sweep = end - start
    if not math.isfinite(sweep) or not math.isfinite(radius) or radius == 0 or not (0 < ratio <= 1):
        raise ValueError("Invalid elliptical path axes or sweep")
    if start == end:
        return 0.0
    span = sweep % math.tau or math.tau
    if ratio == 1:
        return radius * span
    start %= math.tau
    stop = start + span

    # For r(t) = (a cos(t), b sin(t)), integrate speed divided by a.
    def integrate(a: float, b: float) -> float:
        half = (b - a) / 2
        angles = ((a + half + half * x, w) for x, w in _QUADRATURE)
        return half * math.fsum(w * math.hypot(math.sin(t), ratio * math.cos(t)) for t, w in angles)

    def refine(a: float, b: float, whole: float, depth: int) -> float:
        mid = (a + b) / 2
        left, right = integrate(a, mid), integrate(mid, b)
        if depth == 0 or math.isclose(left + right, whole, rel_tol=1e-12):
            return left + right
        return refine(a, mid, left, depth - 1) + refine(mid, b, right, depth - 1)

    quadrant = math.pi / 2
    cuts = [
        i * quadrant for i in range(math.floor(start / quadrant) + 1, math.ceil(stop / quadrant))
    ]
    return radius * math.fsum(
        refine(a, b, integrate(a, b), 20) for a, b in pairwise([start, *cuts, stop])
    )
