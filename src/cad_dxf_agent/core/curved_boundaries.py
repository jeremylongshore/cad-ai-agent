"""Recover closed horizontal boundaries assembled from native DXF lines and arcs."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass

from ezdxf.math import arc_angle_span_deg
from shapely import STRtree
from shapely import points as shapely_points
from shapely.geometry import Polygon

from ..models.cad_schema import EntityRef, EntityType, Point2D
from ..models.zone_schema import DetectedZone, UnresolvedRoomBoundary
from .entity_geometry import entity_points
from .polyline_geometry import polyline_area, polyline_boundary, polyline_length


@dataclass(frozen=True)
class _Edge:
    source: EntityRef
    start: Point2D
    end: Point2D
    bulge: float


def _edges(entity: EntityRef) -> Iterator[_Edge]:
    points = entity_points(entity)
    if entity.entity_type == EntityType.LINE:
        if (
            len(points) == 2
            and (points[0].z or 0) == (points[1].z or 0)
            and (points[0].x, points[0].y) != (points[1].x, points[1].y)
        ):
            yield _Edge(entity, points[0], points[1], 0.0)
        return

    normal = entity.attributes.get("curve_normal", (0, 0, 1))
    geom = entity.geometry
    if normal[0] or normal[1] or not normal[2] or not geom or not points or not geom.radius:
        return
    radius = geom.radius
    center = points[0]
    sign = 1 if normal[2] > 0 else -1
    start = math.radians(geom.start_angle or 0)
    sweep = math.radians(arc_angle_span_deg(geom.start_angle or 0, geom.end_angle or 0))
    if sweep == 0:
        return

    def point(angle: float) -> Point2D:
        return Point2D(
            x=sign * (center.x + radius * math.cos(angle)),
            y=center.y + radius * math.sin(angle),
            z=sign * (center.z or 0),
        )

    # Quarter-turn pieces keep both major arcs and full circles well conditioned.
    count = math.ceil(sweep / (math.pi / 2))
    bulge = sign * math.tan(sweep / count / 4)
    prev = point(start)
    for i in range(1, count + 1):
        end = point(start + sweep * i / count)
        yield _Edge(entity, prev, end, bulge)
        prev = end


def _nodes(
    edges: list[_Edge], tolerance: float
) -> tuple[list[tuple[int, int]], list[list[int]], list[Point2D]]:
    # Endpoint trig can differ from a LINE endpoint by a few ulps. Never bridge a design
    # gap using the wall join grid. The grid is used only as an upper bound on roundoff.
    extent = max(abs(v) for e in edges for p in (e.start, e.end) for v in (p.x, p.y))
    epsilon = min(tolerance / 100, max(tolerance * 1e-9, 8 * math.ulp(extent)))
    cells: dict[tuple[int, int], list[int]] = defaultdict(list)
    positions: list[Point2D] = []
    incident: list[list[int]] = []

    def node(p: Point2D) -> int:
        x, y = math.floor(p.x / epsilon), math.floor(p.y / epsilon)
        for i in range(x - 1, x + 2):
            for j in range(y - 1, y + 2):
                for idx in cells.get((i, j), ()):
                    q = positions[idx]
                    local = 8 * math.ulp(max(abs(p.x), abs(p.y), abs(q.x), abs(q.y)))
                    if math.hypot(p.x - q.x, p.y - q.y) <= min(
                        epsilon, max(local, tolerance * 1e-9)
                    ):
                        return idx
        idx = len(positions)
        cells[x, y].append(idx)
        positions.append(p)
        incident.append([])
        return idx

    ends = []
    for i, edge in enumerate(edges):
        a, b = node(edge.start), node(edge.end)
        incident[a].append(i)
        incident[b].append(i)
        ends.append((a, b))
    return ends, incident, positions


def _near_open_ends(
    positions: list[Point2D], incident: list[list[int]], tolerance: float
) -> dict[int, set[int]]:
    """Associate nearby free ends for review only. They never form a measured ring."""
    free = [i for i, edges in enumerate(incident) if len(edges) == 1]
    neighbors: dict[int, set[int]] = defaultdict(set)
    if len(free) > 1:
        points = shapely_points([(positions[i].x, positions[i].y) for i in free])
        pairs = STRtree(points).query_nearest(
            points, exclusive=True, max_distance=tolerance, all_matches=False
        )
        for a, b in pairs.T:
            neighbors[free[a]].add(free[b])
            neighbors[free[b]].add(free[a])
    return neighbors


def _ring(
    edges: list[_Edge], ends: list[tuple[int, int]], incident: list[list[int]], start: int
) -> DetectedZone | None:
    idx, vertex = start, ends[start][0]
    points, bulges, handles = [], [], set()
    while True:
        edge = edges[idx]
        forward = ends[idx][0] == vertex
        points.append(edge.start if forward else edge.end)
        bulges.append(edge.bulge if forward else -edge.bulge)
        handles.add(edge.source.handle)
        vertex = ends[idx][1] if forward else ends[idx][0]
        first, second = incident[vertex]
        idx = second if first == idx else first
        if idx == start:
            break
    boundary = polyline_boundary(points, bulges, True)
    if len(boundary) < 3:
        return None
    shape = Polygon([(p.x, p.y) for p in boundary])
    if not shape.is_valid or shape.area <= 0:
        return None
    return DetectedZone(
        space=edges[start].source.space,
        boundary=boundary,
        area=polyline_area(points, bulges, True),
        perimeter=polyline_length(points, bulges, True),
        centroid=Point2D(x=shape.centroid.x, y=shape.centroid.y, z=points[0].z or 0),
        source_handles=sorted(handles),
        wall_geometry="native",
    )


def curved_boundaries(
    entities: list[EntityRef],
    layers: set[str] | None,
    tolerance: float,
    unresolved: list[UnresolvedRoomBoundary],
) -> list[DetectedZone]:
    planes: dict[tuple[str, float], list[_Edge]] = defaultdict(list)
    candidates = [
        e
        for e in entities
        if e.entity_type in (EntityType.ARC, EntityType.LINE)
        and (layers is None or e.layer in layers)
    ]
    for entity in candidates:
        if entity.entity_type == EntityType.ARC:
            for edge in _edges(entity):
                planes[entity.space, edge.start.z or 0].append(edge)
    if not planes:
        return []
    for entity in candidates:
        if entity.entity_type == EntityType.LINE:
            for edge in _edges(entity):
                key = (entity.space, edge.start.z or 0)
                if key in planes:
                    planes[key].append(edge)

    zones = []
    for (space, z), edges in planes.items():
        ends, incident, positions = _nodes(edges, tolerance)
        nearby = _near_open_ends(positions, incident, tolerance)
        visited: set[int] = set()
        for start, edge in enumerate(edges):
            if not edge.bulge or start in visited:
                continue
            pending = [ends[start][0]]
            component: set[int] = set()
            vertices: set[int] = set()
            while pending:
                vertex = pending.pop()
                if vertex in vertices:
                    continue
                vertices.add(vertex)
                pending.extend(nearby.get(vertex, ()))
                for idx in incident[vertex]:
                    component.add(idx)
                    pending.append(ends[idx][1] if ends[idx][0] == vertex else ends[idx][0])
            visited.update(component)
            sources = {edges[i].source.handle: edges[i].source for i in component}
            if len(sources) == 1:
                continue  # An isolated arc is not a mixed boundary.
            if all(source.entity_type == EntityType.ARC for source in sources.values()):
                if any(len(incident[v]) == 1 and v not in nearby for v in vertices):
                    continue  # An open chain of arcs is not a mixed wall outline.
                reason = "Arc-only contour requires area review"
            elif all(len(incident[v]) == 2 for v in vertices):
                zone = _ring(edges, ends, incident, start)
                if zone is not None:
                    zones.append(zone)
                    continue
                reason = "Degenerate or intersecting curved outline"
            else:
                reason = "Open or branching curved outline"
            unresolved.extend(
                UnresolvedRoomBoundary(
                    handle=h,
                    entity_type=sources[h].entity_type,
                    layout=space,
                    elevation=z,
                    reason=reason,
                )
                for h in sorted(sources)
            )
    return zones
