"""Zone detector — finds enclosed spaces in architectural drawings.

Deterministic (no LLM). Detection strategies:
1. Closed planar polyline extraction — entities where first vertex ≈ last vertex
2. Native curved outlines assembled from connected lines and arcs
3. Polygonization of straight wall segments, grouped by drawing space and elevation

Each detected zone gets area (shoelace formula), perimeter, centroid,
and a type inferred from interior labels, proportions or physical area.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import pairwise

from shapely import STRtree
from shapely.geometry import LineString, Point, box
from shapely.geometry import Polygon as ShapelyPolygon
from shapely.ops import polygonize, unary_union

from cad_dxf_agent.core.primitive_extractors import LayerClassification, classify_layers
from cad_dxf_agent.models.cad_schema import (
    DrawingContext,
    DrawingUnit,
    EntityRef,
    EntityType,
    Point2D,
)
from cad_dxf_agent.models.zone_schema import (
    DetectedZone,
    UnresolvedRoomBoundary,
    ZoneDetectionResult,
)

from .curved_boundaries import curved_boundaries
from .entity_geometry import entity_is_closed, entity_points
from .polyline_geometry import polyline_area, polyline_boundary, polyline_length
from .units import conversion_factor, zone_area_unit

# Intersecting detail strokes can produce quadratically many faces during noding.
_MAX_WALL_CROSSINGS = 20_000
_MAX_ZONE_OVERLAP_CHECKS = 20_000

# Size heuristics in square feet. Archived schedules used native area.
_AREA_CLOSET_MAX = 20
_AREA_BATHROOM_MAX = 80
_AREA_ROOM_MAX = 300
_AREA_LARGE_ROOM_MAX = 600

# --- Spatial search ---
_LABEL_SEARCH_RADIUS = 100  # Max distance to search for nearby text labels

# --- Aspect ratio ---
HALLWAY_ASPECT_RATIO = 4.0  # Zones with aspect ratio above this are hallways


def detect_zones(
    context: DrawingContext,
    *,
    tolerance: float = 0.5,
    layout: str | None = None,
    replay_legacy_schedule: bool = False,
    separate_elevations: bool = True,
    legacy_room_evidence: bool = False,
    validate_room_boundaries: bool = True,
    join_open_polylines: bool = True,
    measure_native_walls: bool = True,
    trace_native_arcs: bool = True,
) -> ZoneDetectionResult:
    """Detect enclosed zones/rooms from drawing geometry.

    Args:
        context: Drawing context with entities.
        layout: Restrict detection to one named model or paper layout.
        tolerance: Distance threshold for point matching (default 0.5 units).
        replay_legacy_schedule: Reproduce the room and warning rules of v1/v2 evidence.
        legacy_room_evidence: Use declared layers and replay v1–7 nearest-label and size rules.
        validate_room_boundaries: Exclude invalid outlines and retain their source evidence (v11).
        measure_native_walls: Measure source-verified native faces of joined straight walls (v13).
        join_open_polylines: Include straight, open 2D wall chains in face tracing (v12).
        separate_elevations: Find floor boundaries and labels in their horizontal world plane (v5).

    Returns:
        ZoneDetectionResult with detected zones, total area, and confidence.
    """
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("Room boundary tolerance must be positive and finite")
    if layout is not None:
        names = (
            {info.name for info in context.layouts}
            | {e.space for e in context.entities}
            | {"Model"}
        )
        selected = next((name for name in names if name.casefold() == layout.casefold()), None)
        if selected is None:
            raise ValueError(
                f"Unknown layout {layout!r}. Available layouts: {', '.join(sorted(names))}"
            )
        layout = selected
        context = context.model_copy(
            update={"entities": [e for e in context.entities if e.space == layout]}
        )
    if not context.entities:
        return ZoneDetectionResult(
            total_area_unit=zone_area_unit(context, layout) if layout else None
        )

    legacy_room_evidence = legacy_room_evidence or replay_legacy_schedule
    layer_cls = classify_layers(context, include_entity_layers=not legacy_room_evidence)
    structural_layers: set[str] | None = _get_structural_layers(layer_cls)
    if legacy_room_evidence and not structural_layers:
        structural_layers = None  # Older schedules treated an empty layer filter as unrestricted.

    separate_elevations = separate_elevations and not replay_legacy_schedule

    zones: list[DetectedZone] = []

    # Strategy 1: closed planar polyline boundaries
    unresolved: list[UnresolvedRoomBoundary] = []
    polyline_zones = _extract_closed_polylines(
        context,
        structural_layers,
        tolerance,
        not replay_legacy_schedule,
        separate_elevations,
        unresolved if validate_room_boundaries else None,
    )
    zones.extend(polyline_zones)

    if trace_native_arcs and not replay_legacy_schedule:
        zones.extend(curved_boundaries(context.entities, structural_layers, tolerance, unresolved))

    # Trace connected straight walls within each plane
    warnings = [
        f"{item.layout}: invalid {item.entity_type.value} room boundary {item.handle} at elevation "
        f"{item.elevation:g} ({item.reason}). Check the source outline before using room area."
        for item in unresolved
    ]
    line_zones = _extract_line_cycles(
        context,
        structural_layers,
        tolerance,
        warnings,
        separate_elevations,
        join_open_polylines and not replay_legacy_schedule,
        measure_native_walls and not replay_legacy_schedule,
    )
    zones.extend(line_zones)
    # Replaying older schedules must reproduce their original boundary and warning rules.
    ambiguous = (
        [] if replay_legacy_schedule else _overlapping_room_warnings(zones, separate_elevations)
    )
    warnings.extend(ambiguous)

    if legacy_room_evidence:
        text_entities = _collect_text_entities(context, separate_elevations)
        for zone in zones:
            plane = (zone.space, (zone.centroid.z or 0.0) if separate_elevations else None)
            zone.inferred_type = _classify_zone(zone, text_entities.get(plane, []))
    else:
        _assign_room_types(context, zones)

    spaces = {zone.space for zone in zones}
    if len(spaces) > 1:
        warnings.append("Rooms span multiple layouts. Review areas within each layout separately.")
    for zone in zones:
        zone.area_unit = zone_area_unit(context, zone.space)
    total_area = None if warnings else sum(z.area for z in zones)
    total_space = layout or next(iter(spaces), None)
    confidence = min(1.0, len(zones) * 0.2) if zones else 0.0

    return ZoneDetectionResult(
        warnings=warnings,
        unresolved_boundaries=unresolved,
        zones=zones,
        total_area=total_area,
        total_area_unit=zone_area_unit(context, total_space)
        if total_area is not None and total_space
        else None,
        zone_count=len(zones),
        confidence=confidence,
    )


def _zone_polygon(zone: DetectedZone) -> ShapelyPolygon:
    return ShapelyPolygon(
        [(p.x, p.y) for p in zone.boundary],
        [[(p.x, p.y) for p in ring] for ring in zone.holes],
    )


def _overlapping_room_warnings(zones: list[DetectedZone], separate_elevations: bool) -> list[str]:
    """Check for overlap within each measured plane, respecting interior rings and shared walls."""
    by_plane: dict[tuple[str, float | None], list[DetectedZone]] = defaultdict(list)
    for zone in zones:
        elevation = (zone.centroid.z or 0.0) if separate_elevations else None
        by_plane[zone.space, elevation].append(zone)
    warnings = []
    for (space, _), candidates in by_plane.items():
        polygons = [_zone_polygon(zone) for zone in candidates]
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
    structural_layers: set[str] | None,
    tolerance: float,
    include_classic_polylines: bool,
    separate_elevations: bool,
    unresolved: list[UnresolvedRoomBoundary] | None,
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
        if structural_layers is not None and entity.layer not in structural_layers:
            continue

        vertices = entity_points(entity)
        is_closed = entity_is_closed(entity)
        if not vertices or (len(vertices) == 1 and (not is_closed or unresolved is None)):
            continue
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
            join = 0.0 if is_closed and unresolved is not None else tolerance
            if _points_close(working[0], working[-1], join):
                working = working[:-1]
            area = _shoelace_area(working)
            perimeter = _polygon_perimeter(working)
        if unresolved is not None and (is_closed or len(working) >= 3):
            shape = ShapelyPolygon([(p.x, p.y) for p in working]) if len(working) >= 3 else None
            if shape is None or not shape.is_valid or area <= 0:
                reason = "Degenerate outline"
                if shape is not None and shape.convex_hull.area > 0:
                    reason = "Self-intersecting outline"
                unresolved.append(
                    UnresolvedRoomBoundary(
                        handle=entity.handle,
                        entity_type=entity.entity_type,
                        layout=entity.space,
                        elevation=vertices[0].z or 0.0,
                        reason=reason,
                    )
                )
                continue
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


def open_wall_points(entity: EntityRef, tolerance: float) -> list[Point2D]:
    """Native world coordinates of a LINE or straight, open horizontal 2D wall chain."""
    if entity.entity_type == EntityType.LINE:
        return entity_points(entity)[:2]
    if entity.entity_type == EntityType.POLYLINE:
        if entity.attributes.get("polyline_plane") != "horizontal":
            return []
    elif entity.entity_type != EntityType.LWPOLYLINE:
        return []
    if entity_is_closed(entity):
        return []
    points = entity_points(entity)
    if any(entity.attributes.get("bulges", ())[: len(points) - 1]):
        return []
    if len(points) < 2 or (len(points) > 2 and _points_close(points[0], points[-1], tolerance)):
        return []  # The closed-outline pass already handles coincident or near-closed ends.
    if normal := entity.attributes.get("lwpolyline_normal"):
        if normal[0] or normal[1] or not normal[2]:
            return []
        if normal[2] < 0:
            return [Point2D(x=-p.x, y=p.y, z=-(p.z or 0.0)) for p in points]
    return points


@dataclass
class _WallFace:
    polygon: ShapelyPolygon
    # Source segment indices on the exterior followed by the (unordered) holes.
    rings: tuple[tuple[int, ...], ...]
    complete: bool


def _wall_faces(lines: list[LineString], index: STRtree) -> list[_WallFace]:
    faces = []
    for face in polygonize(unary_union(lines)):
        polygon = face.normalize()
        rings = []
        complete = True
        for ring in (polygon.exterior, *polygon.interiors):
            segments: set[int] = set()
            for start, end in pairwise(ring.coords):
                # A GEOS intersection can lie a few ulps off its original line.
                # Require both endpoints to exclude walls that only touch a corner.
                epsilon = 8 * max(math.ulp(v) for v in (*start, *end))
                a, b = Point(start), Point(end)
                envelope = box(a.x - epsilon, a.y - epsilon, a.x + epsilon, a.y + epsilon)
                matched = [
                    int(i)
                    for i in index.query(envelope)
                    if lines[i].distance(a) <= epsilon and lines[i].distance(b) <= epsilon
                ]
                segments.update(matched)
                if not matched:
                    complete = False
            rings.append(tuple(sorted(segments)))
        faces.append(_WallFace(polygon, (rings[0], *sorted(rings[1:])), complete))
    return faces


def _native_face_geometry(
    grid: list[_WallFace], native: list[LineString], tolerance: float
) -> dict[int, ShapelyPolygon]:
    """Recover a unique native enclosure with the same exterior and hole source segments."""
    polygons = [face.polygon for face in grid]
    if not polygons:
        return {}
    index = STRtree(native)
    if _too_many_crossings(native, index):
        return {}
    originals = _wall_faces(native, index)
    counts = Counter(f.rings for f in originals)
    grid_counts = Counter(f.rings for f in grid)
    unique = {f.rings: f.polygon for f in originals if f.complete and counts[f.rings] == 1}
    verified: dict[int, ShapelyPolygon] = {}
    for i, face in enumerate(grid):
        original = unique.get(face.rings)
        if (
            not face.complete
            or original is None
            or grid_counts[face.rings] != 1
            or any(
                abs(a - b) > tolerance
                for a, b in zip(face.polygon.bounds, original.bounds, strict=True)
            )
        ):
            continue
        verified[i] = original

    # Keep connected rooms in one coordinate system when a gap needs the join grid.
    # Include native candidates that shift into a grid-only room at its boundary.
    if 0 < len(verified) < len(grid):
        fallback = set(range(len(grid))) - verified.keys()
        grid_index = STRtree(polygons)
        selected_index = STRtree([verified.get(i, poly) for i, poly in enumerate(polygons)])
        pending = list(fallback)
        while pending:
            polygon = polygons[pending.pop()]
            neighbors = set(grid_index.query(polygon, predicate="touches"))
            neighbors.update(selected_index.query(polygon, predicate="intersects"))
            for neighbor in neighbors - fallback:
                fallback.add(neighbor)
                verified.pop(neighbor, None)
                pending.append(neighbor)
    return verified


def _extract_line_cycles(
    context: DrawingContext,
    structural_layers: set[str] | None,
    tolerance: float,
    warnings: list[str],
    separate_elevations: bool,
    join_open_polylines: bool,
    measure_native_walls: bool,
) -> list[DetectedZone]:
    """Node wall intersections and extract bounded faces within each horizontal plane."""
    by_plane: dict[tuple[str, float | None], list[tuple[LineString, LineString, str]]] = (
        defaultdict(list)
    )
    for entity in context.entities:
        if not join_open_polylines and entity.entity_type != EntityType.LINE:
            continue
        if structural_layers is not None and entity.layer not in structural_layers:
            continue
        points = open_wall_points(entity, tolerance)
        if len(points) < 2:
            continue
        elevation = (points[0].z or 0.0) if separate_elevations else None
        if separate_elevations and any((p.z or 0.0) != elevation for p in points[1:]):
            continue
        for a, b in pairwise(points):
            start = snap_zone_point(a.x, a.y, tolerance)
            end = snap_zone_point(b.x, b.y, tolerance)
            if start != end:
                snapped = LineString([start, end])
                raw = snapped
                if measure_native_walls and (start != (a.x, a.y) or end != (b.x, b.y)):
                    raw = LineString([(a.x, a.y), (b.x, b.y)])
                by_plane[entity.space, elevation].append((snapped, raw, entity.handle))

    zones = []
    for (space, elevation), walls in by_plane.items():
        lines = [line for line, _, _ in walls]
        index = STRtree(lines)
        if _too_many_crossings(lines, index):
            kind = "straight-wall" if join_open_polylines else "LINE"
            warnings.append(
                f"Skipped {kind} zones in {space}: more than {_MAX_WALL_CROSSINGS} wall crossings."
            )
            continue
        grid = _wall_faces(lines, index)
        off_grid = any(line is not raw for line, raw, _ in walls)
        verified = (
            _native_face_geometry(grid, [raw for _, raw, _ in walls], tolerance) if off_grid else {}
        )
        for i, face in enumerate(grid):
            polygon = verified.get(i, face.polygon)
            handles = {walls[i][2] for ring in face.rings for i in ring}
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
                    wall_geometry=("native" if not off_grid or i in verified else "join_grid")
                    if measure_native_walls
                    else None,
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
    if aspect > HALLWAY_ASPECT_RATIO:
        return "hallway"

    # Area-based classification
    return _size_class(zone.area)


def _size_class(area: float, *, converted: bool = False) -> str:
    for cutoff, name in (
        (_AREA_CLOSET_MAX, "closet"),
        (_AREA_BATHROOM_MAX, "bathroom"),
        (_AREA_ROOM_MAX, "room"),
        (_AREA_LARGE_ROOM_MAX, "large_room"),
    ):
        # A unit conversion can put an exact threshold a few ulps below its value.
        if area < cutoff and not (converted and math.isclose(area, cutoff, rel_tol=1e-14)):
            return name
    return "open_area"


def _room_label_candidates(
    context: DrawingContext,
) -> dict[tuple[str, float], list[tuple[Point, str, set[str]]]]:
    labels: dict[tuple[str, float], list[tuple[Point, str, set[str]]]] = defaultdict(list)
    for entity in context.entities:
        if entity.entity_type not in (EntityType.TEXT, EntityType.MTEXT) or not entity.insert_point:
            continue
        tokens = re.findall(r"[^\W\d_]+", (entity.text_content or "").upper())
        types = {_ROOM_TYPE_KEYWORDS[t] for t in tokens if t in _ROOM_TYPE_KEYWORDS}
        if not types:
            continue
        point = entity.insert_point
        anchor = entity.attributes.get("room_label_anchor")
        if (
            anchor is None
            and entity.entity_type == EntityType.TEXT
            and entity.text_geometry
            and (entity.text_geometry.halign or entity.text_geometry.valign)
        ):
            # A cached entity from an older reader lacks its alignment point.
            continue
        anchor = anchor or entity.attributes.get("world_insert")
        x, y, z = anchor if anchor is not None else (point.x, point.y, point.z)
        labels[entity.space, z or 0.0].append((Point(x, y), entity.handle, types))

    return labels


def _assign_room_types(context: DrawingContext, zones: list[DetectedZone]) -> None:
    """Assign recognized label anchors to a single room interior on the same plane."""
    if not zones:
        return
    by_plane: dict[tuple[str, float], list[DetectedZone]] = defaultdict(list)
    for zone in zones:
        by_plane[zone.space, zone.centroid.z or 0.0].append(zone)
    labels = _room_label_candidates(context)
    to_feet = (
        conversion_factor(context.drawing_unit, DrawingUnit.FEET)
        if context.drawing_unit != DrawingUnit.UNITLESS
        else None
    )
    for plane, rooms in by_plane.items():
        occupied: dict[int, set[str]] = defaultdict(set)
        if labels.get(plane):
            polygons = [_zone_polygon(room) for room in rooms]
            index = STRtree(polygons)
            for anchor_point, handle, types in labels[plane]:
                matches = index.query(anchor_point, predicate="within")
                if len(matches) == 1 and polygons[matches[0]].is_valid:
                    row = int(matches[0])
                    occupied[row].update(types)
                    rooms[row].label_handles.append(handle)
        for i, room in enumerate(rooms):
            if names := occupied.get(i):
                room.inferred_type = next(iter(names)) if len(names) == 1 else "unknown"
                room.classification_basis = "label" if len(names) == 1 else "conflicting_labels"
            elif _aspect_ratio(room.boundary) > HALLWAY_ASPECT_RATIO:
                room.inferred_type, room.classification_basis = "hallway", "aspect_ratio"
            elif to_feet is not None and room.space == "Model":
                room.inferred_type = _size_class(room.area * to_feet**2, converted=True)
                room.classification_basis = "area_sq_ft"
            else:
                room.inferred_type, room.classification_basis = "unknown", "unknown_scale"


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


def snap_zone_point(x: float, y: float, tolerance: float) -> tuple[float, float]:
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
