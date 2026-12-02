"""Zone detector — finds enclosed spaces in architectural drawings.

Deterministic (no LLM). Two detection strategies:
1. Closed planar polyline extraction — entities where first vertex ≈ last vertex
2. Polygonization of LINE walls, grouped by drawing space

Each detected zone gets area (shoelace formula), perimeter, centroid,
and a heuristic type label based on area ranges + nearby text.
"""

from __future__ import annotations

import math
from collections import defaultdict
from itertools import pairwise

from shapely import STRtree
from shapely.geometry import LineString, Point, box
from shapely.geometry import Polygon as ShapelyPolygon
from shapely.ops import polygonize, unary_union

from cad_dxf_agent.core.primitive_extractors import LayerClassification, classify_layers
from cad_dxf_agent.models.cad_schema import DrawingContext, EntityType, Point2D
from cad_dxf_agent.models.zone_schema import DetectedZone, ZoneDetectionResult

from .entity_geometry import entity_is_closed, entity_points
from .polyline_geometry import polyline_area, polyline_boundary, polyline_length

# Intersecting detail strokes can produce quadratically many faces during noding.
_MAX_WALL_CROSSINGS = 20_000
_MAX_ZONE_OVERLAP_CHECKS = 20_000

# --- Zone classification thresholds (area in drawing units²) ---
_AREA_CLOSET_MAX = 20
_AREA_BATHROOM_MAX = 80
_AREA_ROOM_MAX = 300
_AREA_LARGE_ROOM_MAX = 600

# --- Spatial search ---
_LABEL_SEARCH_RADIUS = 100  # Max distance to search for nearby text labels

# --- Aspect ratio ---
_HALLWAY_ASPECT_RATIO = 4.0  # Zones with aspect ratio above this are hallways


def detect_zones(
    context: DrawingContext,
    *,
    tolerance: float = 0.5,
    replay_legacy_schedule: bool = False,
    separate_elevations: bool = True,
) -> ZoneDetectionResult:
    """Detect enclosed zones/rooms from drawing geometry.

    Args:
        context: Drawing context with entities.
        tolerance: Distance threshold for point matching (default 0.5 units).
        replay_legacy_schedule: Reproduce the room and warning rules of v1/v2 evidence.
        separate_elevations: Find floor boundaries and labels in their horizontal world plane (v5).

    Returns:
        ZoneDetectionResult with detected zones, total area, and confidence.
    """
    if not context.entities:
        return ZoneDetectionResult()

    layer_cls = classify_layers(context)
    structural_layers = _get_structural_layers(layer_cls)

    # Collect text entities for zone label inference
    separate_elevations = separate_elevations and not replay_legacy_schedule
    text_entities = _collect_text_entities(context, separate_elevations)

    zones: list[DetectedZone] = []

    # Strategy 1: closed planar polyline boundaries
    polyline_zones = _extract_closed_polylines(
        context, structural_layers, tolerance, not replay_legacy_schedule, separate_elevations
    )
    zones.extend(polyline_zones)

    # Strategy 2: connected LINE tracing
    warnings: list[str] = []
    line_zones = _extract_line_cycles(
        context, structural_layers, tolerance, warnings, separate_elevations
    )
    zones.extend(line_zones)
    # Replaying older schedules must reproduce their original boundary and warning rules.
    ambiguous = (
        [] if replay_legacy_schedule else _overlapping_room_warnings(zones, separate_elevations)
    )
    warnings.extend(ambiguous)

    # Classify zone types based on area + nearby text
    for zone in zones:
        plane = (zone.space, (zone.centroid.z or 0.0) if separate_elevations else None)
        zone.inferred_type = _classify_zone(zone, text_entities.get(plane, []))

    total_area = None if ambiguous else sum(z.area for z in zones)
    confidence = min(1.0, len(zones) * 0.2) if zones else 0.0

    return ZoneDetectionResult(
        warnings=warnings,
        zones=zones,
        total_area=total_area,
        zone_count=len(zones),
        confidence=confidence,
    )


def _overlapping_room_warnings(zones: list[DetectedZone], separate_elevations: bool) -> list[str]:
    """Check for overlap within each measured plane, respecting interior rings and shared walls."""
    by_plane: dict[tuple[str, float | None], list[DetectedZone]] = defaultdict(list)
    for zone in zones:
        elevation = (zone.centroid.z or 0.0) if separate_elevations else None
        by_plane[zone.space, elevation].append(zone)
    warnings = []
    for (space, _), candidates in by_plane.items():
        polygons = [
            ShapelyPolygon(
                [(p.x, p.y) for p in zone.boundary],
                [[(p.x, p.y) for p in ring] for ring in zone.holes],
            )
            for zone in candidates
        ]
        tree = STRtree(polygons)
        checks = 0
        for i, poly in enumerate(polygons):
            if not poly.is_valid:
                warnings.append(
                    f"{space}: invalid boundary for zone {candidates[i].zone_id}. Review room area."
                )
                break
            nearby = tree.query(poly)
            previous = nearby[nearby < i]
            checks += len(previous)
            if checks > _MAX_ZONE_OVERLAP_CHECKS:
                warnings.append(f"{space}: too many possible room overlaps to verify the total.")
                break
            overlap = next(
                (j for j in previous if poly.relate_pattern(polygons[j], "T********")), None
            )
            if overlap is not None:
                warnings.append(
                    f"{space}: zones {candidates[overlap].zone_id} and {candidates[i].zone_id} "
                    "overlap in plan. Review the floor-area total before using it."
                )
                break
    return warnings


def _get_structural_layers(layer_cls: LayerClassification) -> set[str]:
    """Get layer names that are likely structural (walls, etc.).

    If no structural layers are classified, accept all layers.
    """
    structural = set(layer_cls.structural)
    if not structural:
        # Fall back to all non-annotation, non-title layers
        all_layers = (
            layer_cls.structural
            + layer_cls.annotation
            + layer_cls.dimension
            + layer_cls.title_border
            + layer_cls.mep
            + layer_cls.other
        )
        structural = set(all_layers) - set(layer_cls.annotation) - set(layer_cls.title_border)
    return structural


def _collect_text_entities(
    context: DrawingContext,
    separate_elevations: bool,
) -> dict[tuple[str, float | None], list[tuple[Point2D, str]]]:
    """Group room labels by layout and, for current measurements, their world elevation."""
    results: dict[tuple[str, float | None], list[tuple[Point2D, str]]] = defaultdict(list)
    for entity in context.entities:
        if entity.entity_type not in (EntityType.TEXT, EntityType.MTEXT):
            continue
        if entity.text_content and entity.insert_point:
            point = entity.insert_point
            if separate_elevations and (world := entity.attributes.get("world_insert")):
                point = Point2D(x=world[0], y=world[1], z=world[2])
            elevation = (point.z or 0.0) if separate_elevations else None
            results[entity.space, elevation].append((point, entity.text_content.strip().upper()))
    return results


def _extract_closed_polylines(
    context: DrawingContext,
    structural_layers: set[str],
    tolerance: float,
    include_classic_polylines: bool,
    separate_elevations: bool,
) -> list[DetectedZone]:
    """Find planar closed boundaries eligible for floor-area detection."""
    zones = []
    for entity in context.entities:
        if entity.entity_type != EntityType.LWPOLYLINE and not (
            include_classic_polylines
            and entity.entity_type == EntityType.POLYLINE
            and entity.attributes.get("polyline_plane") == "horizontal"
        ):
            continue

        # Layer filtering: skip non-structural layers if we have structural ones
        if structural_layers and entity.layer not in structural_layers:
            continue

        vertices = entity_points(entity)
        if len(vertices) < 2:
            continue
        is_closed = entity_is_closed(entity)
        if not is_closed and not _points_close(vertices[0], vertices[-1], tolerance):
            continue

        bulges = entity.attributes.get("bulges", ())
        if separate_elevations and (normal := entity.attributes.get("lwpolyline_normal")):
            if normal[0] != 0 or normal[1] != 0 or not normal[2]:
                continue
            if normal[2] < 0:
                vertices = [Point2D(x=-p.x, y=p.y, z=-(p.z or 0.0)) for p in vertices]
                bulges = [-b for b in bulges]
        if any(bulges if is_closed else bulges[:-1]):
            working = polyline_boundary(vertices, bulges, is_closed)
            area = polyline_area(vertices, bulges, is_closed)
            perimeter = polyline_length(vertices, bulges, is_closed)
            if not is_closed:
                perimeter += math.hypot(
                    vertices[-1].x - vertices[0].x, vertices[-1].y - vertices[0].y
                )
        else:
            working = vertices
            if _points_close(working[0], working[-1], tolerance):
                working = working[:-1]
            if len(working) < 3:
                continue
            area = _shoelace_area(working)
            perimeter = _polygon_perimeter(working)
        if area <= 0 or len(working) < 3:
            continue
        centroid = _polygon_centroid(working)
        if separate_elevations:
            centroid.z = working[0].z or 0.0

        zones.append(
            DetectedZone(
                space=entity.space,
                boundary=working,
                area=area,
                perimeter=perimeter,
                centroid=centroid,
                source_handles=[entity.handle],
            )
        )

    return zones


def _extract_line_cycles(
    context: DrawingContext,
    structural_layers: set[str],
    tolerance: float,
    warnings: list[str],
    separate_elevations: bool,
) -> list[DetectedZone]:
    """Node wall intersections and extract bounded faces within each horizontal plane."""
    by_plane: dict[tuple[str, float | None], list[tuple[LineString, str]]] = defaultdict(list)
    for entity in context.entities:
        if entity.entity_type != EntityType.LINE:
            continue
        if structural_layers and entity.layer not in structural_layers:
            continue
        points = entity_points(entity)
        if len(points) < 2:
            continue
        elevation = (points[0].z or 0.0) if separate_elevations else None
        if separate_elevations and elevation != (points[1].z or 0.0):
            continue
        start, end = (_snap_point(p.x, p.y, tolerance) for p in points[:2])
        if start != end:
            by_plane[entity.space, elevation].append((LineString([start, end]), entity.handle))

    zones = []
    for (space, elevation), walls in by_plane.items():
        lines = [line for line, _ in walls]
        index = STRtree(lines)
        if _too_many_crossings(lines, index):
            warnings.append(
                f"Skipped LINE zones in {space}: more than {_MAX_WALL_CROSSINGS} wall crossings."
            )
            continue
        # Union splits walls at T-junctions and crossings and dissolves duplicate edges.
        for face in polygonize(unary_union(lines)):
            polygon = face.normalize()
            handles: set[str] = set()
            for ring in (polygon.exterior, *polygon.interiors):
                for start, end in pairwise(ring.coords):
                    # A GEOS intersection can lie a few ulps off its original line.
                    # Both endpoints must lie on the source, excluding corner touches.
                    epsilon = 8 * max(math.ulp(v) for v in (*start, *end))
                    a, b = Point(start), Point(end)
                    for i in index.query(
                        box(a.x - epsilon, a.y - epsilon, a.x + epsilon, a.y + epsilon)
                    ):
                        line, handle = walls[i]
                        if line.distance(a) <= epsilon and line.distance(b) <= epsilon:
                            handles.add(handle)
            zones.append(
                DetectedZone(
                    space=space,
                    boundary=[
                        Point2D(x=x, y=y, z=elevation) for x, y in polygon.exterior.coords[:-1]
                    ],
                    holes=[
                        [Point2D(x=x, y=y, z=elevation) for x, y in ring.coords[:-1]]
                        for ring in polygon.interiors
                    ],
                    area=polygon.area,
                    perimeter=polygon.length,
                    centroid=Point2D(x=polygon.centroid.x, y=polygon.centroid.y, z=elevation),
                    source_handles=sorted(handles),
                    confidence=0.8,
                )
            )
    return zones


def _too_many_crossings(lines: list[LineString], index: STRtree) -> bool:
    """Bound face creation on dense cross-hatching without capping sparse floor plans."""
    if len(lines) * (len(lines) - 1) // 2 <= _MAX_WALL_CROSSINGS:
        return False
    crossings = 0
    for i, line in enumerate(lines):
        # Each pair is returned twice; count it only at its lower index.
        crossings += int((index.query(line, predicate="crosses") > i).sum())
        if crossings > _MAX_WALL_CROSSINGS:
            return True
    return False


def _classify_zone(
    zone: DetectedZone,
    text_entities: list[tuple[Point2D, str]],
) -> str:
    """Classify zone type from area, aspect ratio, and nearby text labels."""
    # Check nearby text labels first — they override area heuristics
    nearby_label = _find_nearby_label(zone.centroid, text_entities, max_distance=None)
    if nearby_label is not None:
        # Use label if it contains a recognizable room type keyword
        label_type = _label_to_room_type(nearby_label)
        if label_type is not None:
            return label_type

    # Aspect ratio check for hallways/corridors
    aspect = _aspect_ratio(zone.boundary)
    if aspect > _HALLWAY_ASPECT_RATIO:
        return "hallway"

    # Area-based classification
    area = zone.area
    if area < _AREA_CLOSET_MAX:
        return "closet"
    if area < _AREA_BATHROOM_MAX:
        return "bathroom"
    if area < _AREA_ROOM_MAX:
        return "room"
    if area < _AREA_LARGE_ROOM_MAX:
        return "large_room"
    return "open_area"


def _find_nearby_label(
    centroid: Point2D,
    text_entities: list[tuple[Point2D, str]],
    max_distance: float | None,
) -> str | None:
    """Find the closest text label near a zone centroid."""
    if not text_entities:
        return None

    best_dist = float("inf")
    best_text = None

    for pos, text in text_entities:
        dist = _point_distance(centroid, pos)
        if dist < best_dist:
            if max_distance is not None and dist > max_distance:
                continue
            best_dist = dist
            best_text = text

    # Use adaptive distance threshold if max_distance not specified
    if max_distance is None and best_dist > _LABEL_SEARCH_RADIUS:
        return None

    return best_text


_ROOM_TYPE_KEYWORDS: dict[str, str] = {
    "KITCHEN": "kitchen",
    "BATH": "bathroom",
    "BATHROOM": "bathroom",
    "RESTROOM": "bathroom",
    "BEDROOM": "bedroom",
    "BED": "bedroom",
    "LIVING": "living_room",
    "FAMILY": "family_room",
    "DINING": "dining_room",
    "GARAGE": "garage",
    "CLOSET": "closet",
    "PANTRY": "pantry",
    "LAUNDRY": "laundry",
    "UTILITY": "utility",
    "OFFICE": "office",
    "STUDY": "office",
    "HALLWAY": "hallway",
    "HALL": "hallway",
    "CORRIDOR": "hallway",
    "FOYER": "foyer",
    "ENTRY": "foyer",
    "LOBBY": "lobby",
    "STAIR": "stairwell",
    "STORAGE": "storage",
    "MECHANICAL": "mechanical",
    "MECH": "mechanical",
}


def _label_to_room_type(label: str) -> str | None:
    """Map a text label to a room type keyword."""
    for keyword, room_type in _ROOM_TYPE_KEYWORDS.items():
        if keyword in label:
            return room_type
    return None


# --- Geometry helpers ---


def _points_close(a: Point2D, b: Point2D, tolerance: float) -> bool:
    dx = a.x - b.x
    dy = a.y - b.y
    return (dx * dx + dy * dy) <= tolerance * tolerance


def _point_distance(a: Point2D, b: Point2D) -> float:
    dx = a.x - b.x
    dy = a.y - b.y
    return math.hypot(dx, dy)


def _snap_point(x: float, y: float, tolerance: float) -> tuple[float, float]:
    """Snap coordinates to a grid defined by tolerance for consistent hashing."""
    factor = 1.0 / tolerance
    return (round(x * factor) / factor, round(y * factor) / factor)


def _shoelace_area(vertices: list[Point2D]) -> float:
    """Compute polygon area using Shapely. Returns absolute area."""
    if len(vertices) < 3:
        return 0.0
    coords = [(v.x, v.y) for v in vertices]
    return float(ShapelyPolygon(coords).area)


def _polygon_perimeter(vertices: list[Point2D]) -> float:
    """Compute polygon perimeter using Shapely."""
    if len(vertices) < 3:
        return 0.0
    coords = [(v.x, v.y) for v in vertices]
    return float(ShapelyPolygon(coords).length)


def _polygon_centroid(vertices: list[Point2D]) -> Point2D:
    """Compute polygon centroid using Shapely.

    Falls back to vertex average for degenerate cases (zero-area or < 3 vertices).
    """
    n = len(vertices)
    if n == 0:
        return Point2D(x=0, y=0)
    coords = [(v.x, v.y) for v in vertices]
    if n < 3:
        return Point2D(
            x=sum(v.x for v in vertices) / n,
            y=sum(v.y for v in vertices) / n,
        )
    poly = ShapelyPolygon(coords)
    if poly.area < 1e-12:
        # Degenerate polygon — fall back to vertex average
        return Point2D(
            x=sum(v.x for v in vertices) / n,
            y=sum(v.y for v in vertices) / n,
        )
    c = poly.centroid
    return Point2D(x=c.x, y=c.y)


def _aspect_ratio(vertices: list[Point2D]) -> float:
    """Compute bounding-box aspect ratio using Shapely bounds."""
    if len(vertices) < 2:
        return 1.0
    coords = [(v.x, v.y) for v in vertices]
    if len(coords) >= 3:
        minx, miny, maxx, maxy = ShapelyPolygon(coords).bounds
    else:
        xs = [v.x for v in vertices]
        ys = [v.y for v in vertices]
        minx, miny, maxx, maxy = min(xs), min(ys), max(xs), max(ys)
    width = maxx - minx
    height = maxy - miny
    if width == 0 or height == 0:
        return 1.0
    return float(max(width, height) / min(width, height))
