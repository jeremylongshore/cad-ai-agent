"""Single-floor visibility graph through reviewed native opening segments."""

from __future__ import annotations

import heapq
from collections import defaultdict
from decimal import Decimal
from itertools import combinations, pairwise

from shapely import get_parts, union_all
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient

from ..models.dxf_measure import EgressPath, EgressRoute, Leg, OpeningCheck, OpeningStatus

XY = tuple[float, float]
# Keep coincident vertices on opposite sides of a wall distinct.
Node = tuple[str, int, XY]
Graph = dict[Node, list[tuple[Node, Decimal]]]


def _inspect_openings(
    request: EgressRoute,
    rooms: dict[str, Polygon],
    openings: dict[str, LineString],
    barriers: dict[str, Polygon],
    z: float,
) -> tuple[OpeningCheck, ...]:
    """Only a whole opening on a common boundary can join two rooms."""
    outside = union_all([part.exterior for part in get_parts(union_all(list(rooms.values())))])
    checks = []
    for opening in request.openings:
        line = openings[opening.handle]
        owners = tuple(h for h, poly in rooms.items() if poly.boundary.covers(line))
        blockers = tuple(h for h, area in barriers.items() if area.intersects(line))
        mid = line.interpolate(0.5, normalized=True)
        status: OpeningStatus
        if not owners or len(owners) > 2:
            status = "inaccessible_opening"
        elif opening.state == "blocked" or blockers:
            status = "blocked_door"
        elif opening.role == "stairs":
            status = "stairs"
        elif opening.state != "open" or opening.role == "unknown":
            status = "unknown_exit"
        elif opening.role == "door" and len(owners) == 2:
            status = "door"
        elif opening.role == "exit" and len(owners) == 1 and outside.covers(line):
            status = "exit"
        else:
            status = "inaccessible_opening"
        checks.append(
            OpeningCheck(
                handle=opening.handle,
                rooms=owners,
                midpoint=(mid.x, mid.y, z),
                status=status,
                blockers=blockers,
            )
        )
    return tuple(checks)


def _distance(a: XY, b: XY) -> Decimal:
    dx = Decimal(str(b[0])) - Decimal(str(a[0]))
    dy = Decimal(str(b[1])) - Decimal(str(a[1]))
    return (dx * dx + dy * dy).sqrt()


def _link(graph: Graph, a: Node, b: Node) -> None:
    distance = _distance(a[2], b[2])
    graph[a].append((b, distance))
    graph[b].append((a, distance))


def _bends(part: Polygon) -> set[XY]:
    """Keep only corners where free space turns inward, including obstacle corners."""
    polygon = orient(part, sign=1.0)
    result = set()
    for ring in (polygon.exterior, *polygon.interiors):
        vertices = list(ring.coords)
        for i in range(len(vertices) - 1):
            a, b, c = vertices[i - 1 if i else -2], vertices[i], vertices[i + 1]
            if (b[0] - a[0]) * (c[1] - b[1]) < (b[1] - a[1]) * (c[0] - b[0]):
                result.add(b)
    return result


def _build(
    rooms: dict[str, Polygon],
    barriers: dict[str, Polygon],
    start: Point,
    checks: tuple[OpeningCheck, ...],
) -> tuple[Graph, Node, dict[Node, str]]:
    graph: Graph = defaultdict(list)
    ports: dict[str, list[Node]] = defaultdict(list)
    exits = {}
    origin = None
    blocked = union_all(list(barriers.values()))
    for room, shell in rooms.items():
        for index, part in enumerate(get_parts(shell.difference(blocked))):
            if part.is_empty:
                continue
            points: set[XY] = set()
            if part.contains(start):
                origin = (room, index, (start.x, start.y))
                points.add(origin[2])
            for check in checks:
                if room not in check.rooms or check.status not in ("door", "exit"):
                    continue
                x, y, _ = check.midpoint
                if part.covers(Point(x, y)):
                    node = (room, index, (x, y))
                    points.add(node[2])
                    ports[check.handle].append(node)
                    if check.status == "exit":
                        exits[node] = check.handle
            if len(points) < 2:
                continue
            points.update(_bends(part))
            # Two doors on the same wall need an interior turn, not a wall segment.
            inside = part.representative_point()
            points.add((inside.x, inside.y))
            for a, b in combinations(sorted(points), 2):
                segment = LineString([a, b])
                # The open segment must be inside this room with no wall contact.
                # Endpoints can touch an opening. Obstacle margin edges are usable.
                if part.covers(segment) and segment.relate_pattern(shell, "1F*******"):
                    _link(graph, (room, index, a), (room, index, b))
    for nodes in ports.values():
        if len(nodes) == 2 and nodes[0][0] != nodes[1][0]:
            _link(graph, *nodes)
    if origin is None:
        raise ValueError("The route origin must be strictly inside a single clear room.")
    return graph, origin, exits


def _shortest(graph: Graph, start: Node, exits: dict[Node, str]) -> tuple[list[Node], set[str]]:
    """Dijkstra search with a stable room and coordinate order for equal costs."""
    costs = {start: Decimal(0)}
    previous: dict[Node, Node] = {}
    queue = [(costs[start], start)]
    while queue:
        cost, here = heapq.heappop(queue)
        if cost != costs[here]:
            continue
        if here in exits:
            route = [here]
            while route[-1] != start:
                route.append(previous[route[-1]])
            return route[::-1], {node[0] for node in route}
        for neighbor, length in graph.get(here, ()):
            new = cost + length
            if neighbor not in costs or new < costs[neighbor]:
                previous[neighbor] = here
                costs[neighbor] = new
                heapq.heappush(queue, (new, neighbor))
    return [], {node[0] for node in costs}


def find_route(
    request: EgressRoute,
    rooms: dict[str, Polygon],
    openings: dict[str, LineString],
    barriers: dict[str, Polygon],
    start: Point,
    z: float,
    scale: Decimal,
) -> EgressPath:
    checks = _inspect_openings(request, rooms, openings, barriers, z)
    if any(area.covers(start) for area in barriers.values()):
        return EgressPath(status="blocked_origin", openings=checks)
    graph, origin, exits = _build(rooms, barriers, start, checks)
    route, rooms_reached = _shortest(graph, origin, exits)
    if not route:
        statuses = {c.status for c in checks if not c.rooms or rooms_reached.intersection(c.rooms)}
        if "blocked_door" in statuses:
            return EgressPath(status="blocked_door", openings=checks)
        if "inaccessible_opening" in statuses:
            return EgressPath(status="inaccessible_opening", openings=checks)
        if "stairs" in statuses:
            return EgressPath(status="stairs", openings=checks)
        if not exits or "unknown_exit" in statuses:
            return EgressPath(status="unknown_exit", openings=checks)
        return EgressPath(status="disconnected", openings=checks)

    doors = {c.midpoint[:2]: c.handle for c in checks if c.status == "door"}
    via = []
    legs = []
    total = Decimal(0)
    for a, b in pairwise(route):
        if a[0] != b[0]:
            via.append(doors[a[2]])
            continue
        length = _distance(a[2], b[2]) * scale
        total += length
        legs.append(
            Leg(
                handle=a[0],
                start=(*a[2], z),
                end=(*b[2], z),
                projected=float(length),
                spatial=float(length),
            )
        )
    return EgressPath(
        status="connected",
        openings=checks,
        via=(*via, exits[route[-1]]),
        legs=tuple(legs),
        length=float(total),
    )
