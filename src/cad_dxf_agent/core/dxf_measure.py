"""Read-only measurements from explicitly identified native DXF geometry."""

from __future__ import annotations

import hashlib
import json
import math
from decimal import Context, Decimal, localcontext
from itertools import pairwise
from pathlib import Path
from typing import Any

import ezdxf
from ezdxf.lldxf.const import (
    POLYLINE_CURVE_FIT_VERTICES_ADDED,
    POLYLINE_SPLINE_FIT_VERTICES_ADDED,
    VTX_3D_POLYLINE_VERTEX,
)
from shapely import Point as PlanPoint
from shapely import contains_properly
from shapely.errors import GEOSException
from shapely.geometry import LineString, Polygon

from ..models.cad_schema import DrawingUnit
from ..models.coordination import (
    Artifact,
    CoordinationResult,
    Coverage,
    DxfSource,
    Gap,
    Observation,
    Policy,
    Scope,
)
from ..models.dxf_measure import (
    Area,
    AreaRatio,
    Areas,
    ClearSpan,
    EgressPath,
    EgressRoute,
    Face,
    Leg,
    MeasurementReport,
    PathLengths,
    Point,
    Region,
    Route,
    Selection,
    Trace,
    Witness,
)
from .egress import find_route
from .engineering_rules import evaluate_rules
from .pdf_measure import read_evidence_json
from .review import MAX_SOURCE, ReviewError, ReviewRequest, check_files, operation, same_review
from .sheet_manifest import drawing_snapshot
from .takeoff_engine import TAKEOFF_UNITS
from .units import conversion_factor, drawing_unit_from_document


class MeasureRequest(ReviewRequest):
    source: Path
    selection: Path
    rules: Path | None = None
    verify: Path | None = None


class _GapError(ValueError):
    def __init__(self, handle: str, reason: str):
        self.handle = handle
        super().__init__(reason)


def _handles(measure: ClearSpan | Route | AreaRatio | EgressRoute) -> tuple[str, ...]:
    if isinstance(measure, EgressRoute):
        return measure.handles()
    if isinstance(measure, AreaRatio):
        a, b = measure.numerator, measure.denominator
        return (a.outline, *a.voids, b.outline, *b.voids)
    if isinstance(measure, ClearSpan):
        return (*(face.handle for face in measure.faces), *(measure.obstructions or ()))
    return (*measure.links, *(measure.obstructions or ()))


def _difference(a: Point, b: Point) -> tuple[Decimal, Decimal, Decimal]:
    return (
        Decimal(str(b[0])) - Decimal(str(a[0])),
        Decimal(str(b[1])) - Decimal(str(a[1])),
        Decimal(str(b[2])) - Decimal(str(a[2])),
    )


def _area(points: list[Point]) -> Decimal:
    # Use the same decimal ordinates on the issued and converted drawings.
    offsets = [_difference(points[0], p) for p in points]
    twice = Decimal(0)
    for (x, y, _), (u, v, _) in pairwise(offsets):
        twice += x * v - y * u
    return abs(twice) / 2


class _Geometry:
    """Use WCS for all joins. Only the reported dimensions are converted."""

    def __init__(self, entities: dict[str, Any], elevation: float, scale: Decimal):
        self.entities = entities
        self.z = elevation
        self.scale = scale

    def path(self, handle: str) -> tuple[list[Point], bool]:
        entity = self.entities.get(handle)
        if entity is None:
            raise _GapError(handle, f"{handle} is missing from model space.")
        kind = entity.dxftype()
        if kind == "LINE":
            vertices = [entity.dxf.start, entity.dxf.end]
            closed = False
        elif kind in ("POLYLINE", "LWPOLYLINE"):
            if kind == "POLYLINE":
                if (
                    entity.is_polygon_mesh
                    or entity.is_poly_face_mesh
                    or entity.dxf.flags
                    & (POLYLINE_CURVE_FIT_VERTICES_ADDED | POLYLINE_SPLINE_FIT_VERTICES_ADDED)
                    or any(v.dxf.flags not in (0, VTX_3D_POLYLINE_VERTEX) for v in entity.vertices)
                ):
                    raise _GapError(handle, f"{handle} is a mesh or fitted polyline.")
                vertices = list(entity.points_in_wcs())
            else:
                vertices = list(entity.vertices_in_wcs())
            if entity.has_arc or entity.has_width:
                raise _GapError(handle, f"{handle} has curved or wide segments.")
            closed = entity.is_closed
        else:
            raise _GapError(handle, f"Unsupported {kind} geometry on {handle}.")
        if entity.dxf.get("thickness", 0):
            raise _GapError(handle, f"{handle} has nonzero thickness.")
        points = [(v.x, v.y, v.z) for v in vertices]
        if len(points) < 2 or any(not math.isfinite(c) for p in points for c in p):
            raise _GapError(handle, f"{handle} lacks finite endpoints.")
        if closed and points[0] != points[-1]:
            points.append(points[0])
        return points, closed

    def planar(self, handle: str) -> tuple[list[Point], bool]:
        points, closed = self.path(handle)
        if any(p[2] != self.z for p in points):
            raise _GapError(handle, f"{handle} is outside the selected elevation.")
        return points, closed

    def face(self, face: Face) -> tuple[Point, Point]:
        points, _ = self.planar(face.handle)
        if face.edge is None and len(points) != 2:
            raise _GapError(face.handle, f"Choose an edge of {face.handle}.")
        edge = face.edge or 0
        if edge >= len(points) - 1 or points[edge] == points[edge + 1]:
            raise _GapError(face.handle, f"Missing or zero-length edge of {face.handle}.")
        return points[edge], points[edge + 1]

    def check_clear(
        self,
        footprint: LineString | Polygon | PlanPoint,
        handles: tuple[str, ...] | None,
        subject: str,
    ) -> None:
        if handles is None:
            raise _GapError(subject, "Identify the obstructions or confirm an empty selection.")
        for handle in handles:
            entity = self.entities.get(handle)
            if entity is not None and entity.dxftype() == "CIRCLE":
                center = entity.ocs().to_wcs(entity.dxf.center)
                radius = entity.dxf.radius
                if (
                    entity.dxf.extrusion.x
                    or entity.dxf.extrusion.y
                    or center.z != self.z
                    or not all(math.isfinite(t) for t in (*center, radius))
                    or radius <= 0
                ):
                    raise _GapError(handle, f"Check circle {handle} and its level.")
                if footprint.distance(PlanPoint(center.x, center.y)) <= radius:
                    raise _GapError(handle, f"Obstruction {handle} intersects the footprint.")
                continue
            points, closed = self.planar(handle)
            if closed and len(points) < 4:
                raise _GapError(handle, f"Invalid obstruction {handle}.")
            shape = Polygon(points) if closed else LineString(points)
            if not shape.is_valid or shape.is_empty:
                raise _GapError(handle, f"Invalid obstruction {handle}.")
            if shape.intersects(footprint):
                raise _GapError(handle, f"Obstruction {handle} intersects the measured footprint.")

    def span(self, request: ClearSpan) -> Witness:
        first, second = request.faces
        a, b = self.face(first)
        c, d = self.face(second)
        dx, dy, _ = _difference(a, b)
        squared = dx * dx + dy * dy
        length = squared.sqrt()

        def project(p: Point) -> tuple[Decimal, Decimal]:
            x, y, _ = _difference(a, p)
            return (x * dx + y * dy, y * dx - x * dy)

        left, offset = project(c)
        right, other = project(d)
        if not offset or offset != other:
            raise _GapError(second.handle, "Choose distinct parallel faces.")
        low, high = sorted((left, right))
        low, high = max(Decimal(0), low), min(squared, high)
        if low >= high:
            raise _GapError(second.handle, "The finite faces have no overlapping length.")

        def point(t: Decimal, distance: Decimal = Decimal(0)) -> Point:
            x = Decimal(str(a[0])) + (t * dx - distance * dy) / squared
            y = Decimal(str(a[1])) + (t * dy + distance * dx) / squared
            return float(x), float(y), self.z

        strip = Polygon([point(low), point(high), point(high, offset), point(low, offset)])
        if not strip.is_valid or strip.area <= 0:
            raise _GapError(second.handle, "The overlap cannot be resolved at this precision.")
        self.check_clear(strip, request.obstructions, first.handle)
        mid = (low + high) / 2
        return Witness(
            start=point(mid),
            end=point(mid, offset),
            span=float(abs(offset) * self.scale / length),
            overlap=float((high - low) * self.scale / length),
        )

    def area(self, region: Region) -> tuple[Area, Decimal]:
        def polygon(handle: str) -> tuple[Polygon, Decimal]:
            points, closed = self.planar(handle)
            if not closed or len(points) < 4:
                raise _GapError(handle, f"{handle} must be a closed area boundary.")
            shape = Polygon(points)
            if not shape.is_valid or shape.area <= 0:
                raise _GapError(handle, f"{handle} has invalid or zero area.")
            return shape, _area(points)

        shell, gross = polygon(region.outline)
        holes = []
        deductions = []
        for handle in region.voids:
            hole, area = polygon(handle)
            holes.append(hole)
            deductions.append(area)
            if not contains_properly(shell, hole):
                raise _GapError(handle, f"Void {handle} must lie strictly inside {region.outline}.")
        net = Polygon(shell.exterior, [hole.exterior for hole in holes])
        remaining = gross - sum(deductions)
        if not net.is_valid or remaining <= 0:
            raise _GapError(
                region.outline, f"Overlapping voids or zero net area in {region.outline}."
            )
        factor = self.scale**2
        return Area(
            gross=float(gross * factor),
            deductions=tuple(float(d * factor) for d in deductions),
            net=float(remaining * factor),
        ), remaining

    def egress(self, request: EgressRoute) -> EgressPath:
        entity = self.entities.get(request.origin)
        if entity is None or entity.dxftype() != "POINT":
            raise _GapError(request.origin, "Choose a native POINT as the origin.")
        x, y, z = entity.dxf.location
        start = PlanPoint(x, y)
        if z != self.z or not start.is_valid:
            raise _GapError(request.origin, "The origin must be on the selected level.")

        rooms: dict[str, Polygon] = {}
        for handle in request.rooms:
            points, closed = self.planar(handle)
            if not closed or len(points) < 4:
                raise _GapError(handle, f"Room {handle} requires a closed boundary.")
            room = Polygon([p[:2] for p in points])
            if not room.is_valid or room.area <= 0:
                raise _GapError(handle, f"Invalid room boundary {handle}.")
            if any(room.relate_pattern(other, "T********") for other in rooms.values()):
                raise _GapError(handle, f"Room {handle} overlaps another selected room.")
            rooms[handle] = room
        if not any(room.contains(start) for room in rooms.values()):
            raise _GapError(
                request.origin, "The origin must lie strictly inside one selected room."
            )

        openings: dict[str, LineString] = {}
        for opening in request.openings:
            points, closed = self.planar(opening.handle)
            if closed or len(points) != 2 or points[0] == points[1]:
                raise _GapError(opening.handle, "Each opening requires one straight segment.")
            segment = LineString([p[:2] for p in points])
            if any(segment.intersects(other) for other in openings.values()):
                raise _GapError(
                    opening.handle, f"Opening {opening.handle} touches another opening."
                )
            openings[opening.handle] = segment

        margin = float(Decimal(str(request.obstacle_margin)) / self.scale)
        barriers = {}
        for handle in request.obstructions:
            points, closed = self.planar(handle)
            xy = [p[:2] for p in points]
            if closed and len(xy) < 4:
                raise _GapError(handle, f"Invalid obstruction {handle}.")
            shape = Polygon(xy) if closed else LineString(xy)
            if not shape.is_valid:
                raise _GapError(handle, f"Invalid obstruction {handle}.")
            expanded = shape.buffer(margin, cap_style="square", join_style="mitre")
            if expanded.is_empty or not contains_properly(expanded, shape):
                raise _GapError(handle, f"Cannot resolve the margin at {handle}.")
            barriers[handle] = expanded
        return find_route(request, rooms, openings, barriers, start, z, self.scale)

    def route(self, request: Route) -> PathLengths:
        top = self.z if request.max_elevation is None else request.max_elevation
        paths = []
        for handle in request.links:
            vertices, closed = self.path(handle)
            if closed or any(not self.z <= v[2] <= top for v in vertices):
                raise _GapError(handle, f"Link {handle} is closed or outside the selected level.")
            paths.append(vertices)

        # The order is explicit. The second link determines the first link's direction.
        if len(paths) > 1 and paths[0][0] in (paths[1][0], paths[1][-1]):
            paths[0].reverse()
        seen: set[Point] = {paths[0][0]}
        end = paths[0][0]
        legs = []
        projected = spatial = Decimal(0)
        for handle, vertices in zip(request.links, paths, strict=True):
            if vertices[-1] == end:
                vertices.reverse()
            if vertices[0] != end:
                raise _GapError(handle, f"Link {handle} does not meet the previous XYZ endpoint.")
            for start, end in pairwise(vertices):
                if end in seen:
                    raise _GapError(handle, f"Link {handle} repeats a route vertex.")
                seen.add(end)
                dx, dy, dz = _difference(start, end)
                run = (dx * dx + dy * dy).sqrt() * self.scale
                distance = (dx * dx + dy * dy + dz * dz).sqrt() * self.scale
                projected += run
                spatial += distance
                legs.append(
                    Leg(
                        handle=handle,
                        start=start,
                        end=end,
                        projected=float(run),
                        spatial=float(distance),
                    )
                )
        footprint = (
            LineString([legs[0].start, *(leg.end for leg in legs)])
            if projected
            else PlanPoint(legs[0].start)
        )
        self.check_clear(footprint, request.obstructions, request.links[0])
        return PathLengths(
            legs=tuple(legs),
            projected=float(projected),
            spatial=float(spatial),
        )


def _calculate(
    geometry: _Geometry, measure: ClearSpan | Route | AreaRatio
) -> tuple[Witness | PathLengths | Areas, float]:
    if isinstance(measure, ClearSpan):
        span = geometry.span(measure)
        return span, span.span
    if isinstance(measure, Route):
        path = geometry.route(measure)
        return path, path.spatial if measure.kind == "route_spatial" else path.projected
    numerator, top = geometry.area(measure.numerator)
    denominator, bottom = geometry.area(measure.denominator)
    if denominator.net <= 0:
        raise _GapError(measure.denominator.outline, "The denominator must be positive.")
    ratio = float(top / bottom)
    return Areas(numerator=numerator, denominator=denominator, ratio=ratio), ratio


def _measure(doc, digest: str, selection: Selection) -> tuple[Trace, CoordinationResult]:
    measure = selection.measure
    handles = tuple(dict.fromkeys(_handles(measure)))
    sources = tuple(
        DxfSource(kind="dxf", source_sha256=digest, layout="Model", handle=h) for h in handles
    )
    native = drawing_unit_from_document(doc)
    scale = None
    calculation: Witness | PathLengths | Areas | EgressPath | None = None
    value = None
    gaps: tuple[Gap, ...] = ()
    try:
        if native == DrawingUnit.UNITLESS:
            raise _GapError(handles[0], "Set the drawing's $INSUNITS before measuring.")
        mm = DrawingUnit.MILLIMETERS
        scale = Decimal(str(conversion_factor(native, mm))) / Decimal(
            str(conversion_factor(TAKEOFF_UNITS[selection.unit], mm))
        )
        if not selection.level or selection.elevation is None:
            raise _GapError(handles[0], "Identify a single level and its native elevation.")
        selected = set(handles)
        entities = {e.dxf.handle: e for e in doc.modelspace() if e.dxf.handle in selected}
        geometry = _Geometry(entities, selection.elevation, scale)
        if isinstance(measure, EgressRoute):
            calculation = geometry.egress(measure)
            value = calculation.length
            if value is None:
                issue = next(
                    (o.handle for o in calculation.openings if o.status == calculation.status),
                    measure.origin,
                )
                reason = calculation.status.replace("_", " ")
                raise _GapError(issue, f"No confirmed single-floor route ({reason}).")
        else:
            calculation, value = _calculate(geometry, measure)
    except _GapError as exc:
        gaps = (Gap(source_index=handles.index(exc.handle), reason=str(exc)),)
    except (ArithmeticError, GEOSException) as exc:
        raise ReviewError("invalid", "Unable to resolve the selected geometry.") from exc

    trace = Trace(
        source_sha256=digest,
        selection=selection,
        drawing_unit=native.name,
        scale=float(scale) if scale else None,
        calculation=calculation,
    )
    data = json.dumps(trace.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()
    policy = "Selected native DXF geometry"
    warnings: tuple[str, ...] = ()
    if isinstance(measure, EgressRoute):
        policy = "Single-floor visibility graph through opening midpoints"
        warnings = (
            "Only selected geometry and designated exits are considered. Stairs stop the search.",
            "The obstacle margin applies to the centerline. Wall clearance, door swing, "
            "capacity and regulatory compliance remain unverified.",
        )
    elif not isinstance(measure, AreaRatio):
        warnings = ("Obstruction checks cover only the supplied handles in plan projection.",)
    result = CoordinationResult(
        schema_version=1,
        operation=f"dxf.{measure.kind}",
        policy=Policy(name=policy, version="1", tolerance=0),
        sources=sources,
        scope=Scope(layouts=("Model",), levels=(selection.level,) if selection.level else ()),
        coverage=Coverage(eligible=1, evaluated=0 if gaps else 1, unresolved=gaps),
        status="review" if gaps else "complete",
        value=value,
        unit="ratio" if isinstance(measure, AreaRatio) else selection.unit,
        reason=gaps[0].reason if gaps else None,
        evidence=tuple(
            Observation(source_index=i, description=f"Selected model geometry {handle}")
            for i, handle in enumerate(handles)
        ),
        warnings=warnings,
        artifacts=(
            Artifact(
                role="verified trace",
                media_type="application/json",
                sha256=hashlib.sha256(data).hexdigest(),
                byte_length=len(data),
                generator="measure-dxf/v1",
                member="trace.json",
            ),
        ),
    )
    return trace, result


@operation
def measure_dxf(request: MeasureRequest) -> MeasurementReport:
    """Replay the original selection and file even when verifying a prior result."""
    check_files(request.source, limit=MAX_SOURCE)
    check_files(request.selection, request.rules, request.verify)
    selection = Selection.model_validate(read_evidence_json(request.selection))
    with drawing_snapshot(request.source) as (path, digest), localcontext(Context(prec=50)):
        trace, measurement = _measure(ezdxf.readfile(path), digest, selection)
    report = MeasurementReport(
        trace=trace,
        result=evaluate_rules(request.rules, measurement) if request.rules else measurement,
    )
    if request.verify and not same_review(
        read_evidence_json(request.verify), report.model_dump(mode="json")
    ):
        raise ReviewError(
            "changed", "Saved measurement differs from the drawing, selection or rules."
        )
    return report
