"""Count symbol placements, retaining one evidence handle per native INSERT."""

from __future__ import annotations

import math

from ezdxf.entities import Insert
from ezdxf.math import Vec3
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.base import BaseGeometry

from ..models.cad_schema import EntityRef
from ..models.region_schema import BoundingBox, NormalizedRegion, RegionType


def placement_count(entity: EntityRef) -> int:
    return int(entity.attributes.get("insert_count", 1))


def grid_data(insert: Insert) -> dict:
    """Store projected origin and steps without expanding rows, columns or nested geometry."""
    dxf = insert.dxf
    ocs = insert.ocs()
    origin = ocs.to_wcs(dxf.insert)
    angle = dxf.rotation % 360
    if angle % 90 == 0:
        # Keep exact axis alignment for placements on an inclusive selection edge.
        cosine, sine = ((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0))[int(angle // 90)]
    else:
        cosine, sine = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    row = ocs.to_wcs(Vec3(-sine * dxf.row_spacing, cosine * dxf.row_spacing, 0))
    column = ocs.to_wcs(Vec3(cosine * dxf.column_spacing, sine * dxf.column_spacing, 0))
    return {
        "origin": (origin.x, origin.y),
        "rows": dxf.row_count if dxf.row_spacing else 1,
        "columns": dxf.column_count if dxf.column_spacing else 1,
        "row_step": (row.x, row.y),
        "column_step": (column.x, column.y),
    }


def _indices(first: float, last: float, size: int) -> tuple[int, int]:
    # Allow arithmetic roundoff at a grid position that lies on a selection edge.
    if first > size or last < -1:
        return 1, 0
    return math.ceil(max(0, first - 1e-9)), math.floor(min(size - 1, last + 1e-9))


class PlacementRegion:
    def __init__(self, bounds: BoundingBox, selection: NormalizedRegion | None):
        self.rectangle = True
        self.circle = None
        self.shape: BaseGeometry = box(bounds.min_x, bounds.min_y, bounds.max_x, bounds.max_y)
        if (
            selection
            and selection.source_type == RegionType.CIRCLE_SELECT
            and selection.radius is not None
        ):
            self.rectangle = False
            self.circle = (selection.center.x, selection.center.y, selection.radius)
        elif selection and selection.polygon and len(selection.polygon) >= 3:
            self.rectangle = False
            self.shape = Polygon([(p.x, p.y) for p in selection.polygon])

        if self.circle:
            x, y, r = self.circle
            self.bounds = (x - r, y - r, x + r, y + r)
        else:
            self.bounds = self.shape.bounds

    def _contains(self, x: float, y: float) -> bool:
        if self.circle is not None:
            cx, cy, r = self.circle
            return math.hypot(x - cx, y - cy) <= r
        if self.rectangle:
            xmin, ymin, xmax, ymax = self.bounds
            return xmin <= x <= xmax and ymin <= y <= ymax
        return bool(self.shape.covers(Point(x, y)))

    def count(self, entity: EntityRef) -> int | None:
        grid = entity.attributes.get("insert_grid")
        if grid is None:
            if placement_count(entity) > 1 or entity.insert_point is None:
                return None
            return int(self._contains(entity.insert_point.x, entity.insert_point.y))
        x, y = grid["origin"]
        rows, columns = grid["rows"], grid["columns"]
        row_step, col_step = grid["row_step"], grid["column_step"]
        corners = [
            (x + i * row_step[0] + j * col_step[0], y + i * row_step[1] + j * col_step[1])
            for i in (0, rows - 1)
            for j in (0, columns - 1)
        ]
        xmin, ymin, xmax, ymax = self.bounds
        xs, ys = zip(*corners, strict=True)
        if max(xs) < xmin or min(xs) > xmax or max(ys) < ymin or min(ys) > ymax:
            return 0
        if (self.rectangle or self.circle) and all(self._contains(*point) for point in corners):
            return int(rows * columns)
        if rows > columns:
            rows, columns = columns, rows
            row_step, col_step = col_step, row_step
        # Clip a line of grid positions at a time. Memory does not grow with the
        # number of installed symbols. Projected steps can be zero for tilted grids.
        return sum(
            self._count_line(x + i * row_step[0], y + i * row_step[1], col_step, columns)
            for i in range(rows)
        )

    def _count_line(self, x: float, y: float, step: tuple[float, float], size: int) -> int:
        dx, dy = step
        length = math.hypot(dx, dy)
        if size == 1 or length == 0:
            return size if self._contains(x, y) else 0
        if self.rectangle:
            xmin, ymin, xmax, ymax = self.bounds
            lo, hi = 0, size - 1
            for base, delta, lower, upper in ((x, dx, xmin, xmax), (y, dy, ymin, ymax)):
                if delta == 0:
                    if not lower <= base <= upper:
                        return 0
                    continue
                first, last = (lower - base) / delta, (upper - base) / delta
                first_index, last_index = _indices(min(first, last), max(first, last), size)
                lo, hi = max(lo, first_index), min(hi, last_index)
            return max(0, hi - lo + 1)
        if self.circle:
            cx, cy, r = self.circle
            ux, uy = dx / length, dy / length
            distance = abs((cx - x) * uy - (cy - y) * ux)
            if distance > r:
                return 0
            middle = ((cx - x) * ux + (cy - y) * uy) / length
            half = math.sqrt((r - distance) * (r + distance)) / length
            lo, hi = _indices(middle - half, middle + half, size)
            return max(0, hi - lo + 1)

        line = LineString([(x, y), (x + (size - 1) * dx, y + (size - 1) * dy)])
        overlap = self.shape.intersection(line)
        pieces = list(overlap.geoms) if hasattr(overlap, "geoms") else [overlap]
        # A concave polygon may cut a line into disjoint intervals or single points.
        # Merge integer ranges so a vertex shared by two pieces counts just once.
        intervals = []
        for piece in pieces:
            if piece.is_empty:
                continue
            xmin, ymin, xmax, ymax = piece.bounds
            ends = (
                ((xmin - x) / dx, (xmax - x) / dx)
                if abs(dx) >= abs(dy)
                else ((ymin - y) / dy, (ymax - y) / dy)
            )
            lo, hi = _indices(min(ends), max(ends), size)
            if lo <= hi:
                intervals.append((lo, hi))
        count, previous = 0, -1
        for lo, hi in sorted(intervals):
            count += max(0, hi - max(lo, previous + 1) + 1)
            previous = max(previous, hi)
        return count
