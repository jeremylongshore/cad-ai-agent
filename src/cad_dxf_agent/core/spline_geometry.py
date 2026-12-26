"""Bound 3D path length from a native control-defined DXF spline."""

from __future__ import annotations

import math
from collections import Counter

import numpy as np
from numpy.typing import NDArray

from ..models.cad_schema import EntityRef
from .entity_geometry import entity_points

_Array = NDArray[np.float64]


def _bezier_span(control: _Array, knots: _Array, i: int, degree: int) -> _Array:
    """Extract the span's homogeneous Bézier controls by evaluating its blossom."""
    order = degree + 1
    start = i - degree
    work = np.broadcast_to(control[start : i + 1], (order, order, 4)).copy()
    for level in range(1, order):
        # Control j of the result uses degree-j left and j right endpoint arguments.
        parameter = np.where(np.arange(order) < order - level, knots[i], knots[i + 1])
        left = knots[start + level : i + 1]
        right = knots[i + 1 : i + 1 + len(left)]
        alpha = ((parameter[:, None] - left) / (right - left))[:, :, None]
        work[:, level:] = (1 - alpha) * work[:, level - 1 : -1] + alpha * work[:, level:]
    return work[:, -1]


def _bounded_length(span: _Array, tolerance: float, budget: int) -> tuple[float, int] | None:
    """Bisect in homogeneous space until chord and control-polygon lengths agree."""
    # Positive rational weights keep each Bézier subarc variation-diminishing:
    # its chord bounds length below and its control polygon bounds length above.
    panels = span[None, :, :]
    order = len(span)
    while (cost := len(panels) * order * order) <= budget:
        budget -= cost
        points = panels[:, :, :3] / panels[:, :, 3:]
        lower = np.linalg.norm(points[:, -1] - points[:, 0], axis=1).sum()
        upper = np.linalg.norm(np.diff(points, axis=1), axis=2).sum()
        if upper - lower <= 2 * min(tolerance, upper * 1e-7):
            return float((upper + lower) / 2), budget
        if 2 * cost > budget:
            break
        halves = np.empty((len(panels), 2, order, 4))
        work = panels
        for k in range(order):
            halves[:, 0, k] = work[:, 0]
            halves[:, 1, -1 - k] = work[:, -1]
            work = (work[:, :-1] + work[:, 1:]) * 0.5
        panels = halves.reshape(-1, order, 4)
    return None


def spline_length(entity: EntityRef, tolerance: float) -> float | None:
    """Return length in native units, or None if the definition or bounds are insufficient."""
    data = entity.attributes
    degree = data.get("spline_degree")
    if type(degree) is not int or not 1 <= degree <= 16:
        return None
    points = entity_points(entity)
    count = len(points)
    if count <= degree or count > 20_000:
        return None
    try:
        knots = np.asarray(data.get("spline_knots", ()), dtype=float)
        weights = np.asarray(data.get("spline_weights", ()), dtype=float)
        flags = data["spline_flags"]
        if knots.shape != (count + degree + 1,) or weights.shape not in ((0,), (count,)):
            return None
        if not np.isfinite(knots).all() or (knots[1:] < knots[:-1]).any():
            return None
        if (
            (flags & 4 and not weights.size)
            or not np.isfinite(weights).all()
            or (weights <= 0).any()
        ):
            return None
        if not flags & 4 and weights.size and not (weights == weights[0]).all():
            return None
        first, last = knots[degree], knots[count]
        if first >= last or any(
            mult > (degree + 1 if k in (knots[0], knots[-1]) else degree)
            for k, mult in Counter(knots).items()
        ):
            return None
        xyz = np.array([(p.x, p.y, p.z or 0.0) for p in points])
        if not np.isfinite(xyz).all():
            return None
        with np.errstate(over="raise", invalid="raise", divide="raise", under="raise"):
            w = weights / weights.max() if weights.size else np.ones(count)
            control = np.column_stack(((xyz - xyz[0]) * w[:, None], w))
            spans = [i for i in range(degree, count) if knots[i] < knots[i + 1]]
            lengths: list[float] = []
            budget = 4_000_000  # Bound subdivision work and memory on a single entity.
            for i in spans:
                budget -= (degree + 1) ** 3
                if budget <= 0:
                    return None
                span = _bezier_span(control, knots, i, degree)
                if i == spans[0]:
                    start = span[0, :3] / span[0, 3]
                result = _bounded_length(span, tolerance / len(spans), budget)
                if result is None:
                    return None
                length, budget = result
                lengths.append(length)
            total = math.fsum(lengths)
            if flags & 3 and math.dist(start, span[-1, :3] / span[-1, 3]) > 1e-12 * total:
                return None
            return total if math.isfinite(total) else None
    except (ValueError, TypeError, KeyError, ArithmeticError):
        return None
