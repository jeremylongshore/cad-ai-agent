"""Bounds and point distance for a parametric ellipse arc in the viewing plane."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from ezdxf.math import BoundingBox2d, Vec2


@dataclass(frozen=True)
class ProjectedArc:
    """XY image of a 3D elliptical arc, including an edge-on projection."""

    center: Vec2
    cosine_axis: Vec2
    sine_axis: Vec2
    start: float
    sweep: float

    def _on_arc(self, angle: float) -> bool:
        return (angle - self.start) % math.tau <= self.sweep

    def _offset(self, angle: float) -> Vec2:
        return self.cosine_axis * math.cos(angle) + self.sine_axis * math.sin(angle)

    def extrema(self) -> list[Vec2]:
        """Endpoints and coordinate extrema on the swept interval."""
        angles = [self.start, self.start + self.sweep]
        for a, b in zip(self.cosine_axis, self.sine_axis, strict=True):
            extremum = math.atan2(b, a)
            angles.extend(t for t in (extremum, extremum + math.pi) if self._on_arc(t))
        return [self.center + self._offset(angle) for angle in angles]

    @property
    def bounding_box(self) -> BoundingBox2d:
        return BoundingBox2d(self.extrema())

    def distance(self, point: Vec2) -> float:
        # Subtract the center first to preserve precision on survey coordinates.
        relative = point - self.center
        u, v = self.cosine_axis, self.sine_axis
        a, b = -relative.dot(v), -relative.dot(u)
        cross = u.dot(v)
        difference = v.dot(v) - u.dot(u)
        # Stationary squared distance satisfies (curve - point) dot tangent = 0.
        # t = tan(angle/2) converts this equation to a quartic. Include pi, which
        # has no finite t, and both ends of the clipped parameter interval.
        coefficients = (
            cross - a,
            -2 * (b + difference),
            -6 * cross,
            2 * (difference - b),
            a + cross,
        )
        angles = [self.start, self.start + self.sweep]
        if self._on_arc(math.pi):
            angles.append(math.pi)
        for root in np.roots(coefficients):
            if abs(root.imag) <= 1e-8 * max(1.0, abs(root.real)):
                angle = 2 * math.atan(root.real)
                if self._on_arc(angle):
                    angles.append(angle)
        return min(float(relative.distance(self._offset(angle))) for angle in angles)
