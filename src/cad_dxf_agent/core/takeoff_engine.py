"""Takeoff engine — automated quantity extraction from drawings.

Orchestrates zone areas, symbol counts, linear measurements, and
block counts into a structured TakeoffReport. Deterministic (no LLM).

Public API:
    generate_takeoff(context, zones=None) -> TakeoffReport
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable
from decimal import ROUND_HALF_EVEN, Decimal
from functools import reduce
from itertools import pairwise
from operator import add

from ezdxf.lldxf.validator import make_table_key
from ezdxf.math import arc_angle_span_deg

from cad_dxf_agent.core.units import DrawingUnitMismatchError, conversion_factor
from cad_dxf_agent.core.zone_detector import detect_zones
from cad_dxf_agent.models.cad_schema import (
    DrawingContext,
    DrawingUnit,
    EntityRef,
    EntityType,
    Point2D,
)
from cad_dxf_agent.models.takeoff_schema import (
    IncompleteLinearTakeoff,
    TakeoffCategory,
    TakeoffItem,
    TakeoffReport,
    TakeoffReportItem,
    UnmeasuredPath,
)
from cad_dxf_agent.models.zone_schema import ZoneDetectionResult

from .block_quantities import placement_count
from .ellipse_geometry import ellipse_length
from .entity_geometry import entity_is_closed, entity_points
from .pdf_classifier import pdf_takeoff_review
from .polyline_geometry import polyline_length
from .spline_geometry import spline_length

PATH_TYPES = frozenset(
    {
        EntityType.LINE,
        EntityType.LWPOLYLINE,
        EntityType.POLYLINE,
        EntityType.ARC,
        EntityType.CIRCLE,
        EntityType.ELLIPSE,
        EntityType.SPLINE,
    }
)

DEFAULT_JOIN_MM = 0.5

TAKEOFF_UNITS = {
    "mm": DrawingUnit.MILLIMETERS,
    "cm": DrawingUnit.CENTIMETERS,
    "m": DrawingUnit.METERS,
    "in": DrawingUnit.INCHES,
    "ft": DrawingUnit.FEET,
    "yd": DrawingUnit.YARDS,
}


class PdfTakeoffUnavailableError(ValueError):
    """PDF import evidence does not support an automatic whole-drawing quantity."""


def generate_takeoff(
    context: DrawingContext,
    *,
    zones: ZoneDetectionResult | None = None,
    unit: str | None = None,
    join_mm: float | None = None,
    full_evidence: bool = False,
    linear_types: frozenset[EntityType] = PATH_TYPES,
    spatial_lengths: bool = True,
    native_table_names: bool = True,
    stable_linear_quantities: bool = True,
    round_room_areas: bool = True,
) -> TakeoffReport:
    """Generate a comprehensive takeoff report from a drawing.

    Args:
        context: Drawing context with entities.
        zones: Pre-computed zone detection for this context, if available.
        unit: Physical output unit for model space. Omit for the native all-layout report.
        join_mm: Room boundary tolerance in millimeters. Defaults to 0.5 mm for physical
            reports or 0.5 drawing units for native reports.
        native_table_names: Use DXF table identity before rounding layer quantities.
        stable_linear_quantities: Accumulate and round layer lengths using schedule version 17.
        round_room_areas: Round each room for standalone reports and historical schedules.
        full_evidence: Include every contributing linear handle in the report.
        spatial_lengths: Include elevation and ordinary 3D polylines (schedule version 4).
        linear_types: Path types to measure when reproducing an earlier schedule.

    Returns:
        TakeoffReport with categorized items.
    """
    review = pdf_takeoff_review(context.metadata)
    if review:
        raise PdfTakeoffUnavailableError(review)
    factor = 1.0
    if unit is not None:
        if unit not in TAKEOFF_UNITS:
            raise ValueError(f"Unknown takeoff unit {unit!r}")
        if context.drawing_unit == DrawingUnit.UNITLESS:
            raise DrawingUnitMismatchError(
                "Physical takeoff requires a DXF with known $INSUNITS. "
                "Set the drawing units or omit --unit for native quantities."
            )
        factor = conversion_factor(context.drawing_unit, TAKEOFF_UNITS[unit])
        if join_mm is None:
            join_mm = DEFAULT_JOIN_MM
        # Paper-space geometry describes printed sheets and may have a different scale.
        if any(entity.space != "Model" for entity in context.entities):
            context = DrawingContext(
                file_path=context.file_path,
                drawing_unit=context.drawing_unit,
                layers=context.layers,
                blocks=context.blocks,
                entities=[entity for entity in context.entities if entity.space == "Model"],
            )
            zones = None

    if zones is None:
        zones = detect_zones(
            context,
            tolerance=takeoff_zone_tolerance(context, join_mm),
            replay_legacy_schedule=EntityType.POLYLINE not in linear_types,
        )

    items: list[TakeoffItem] = []

    if native_table_names:
        context = _table_named_context(context)

    # 1. Block/symbol counts
    items.extend(_count_symbols(context))

    # 2. Linear measurements (wall lengths, pipe runs, etc.)
    items.extend(
        _measure_linear(
            context,
            factor=factor,
            unit=unit,
            full_evidence=full_evidence,
            linear_types=linear_types,
            spatial_lengths=spatial_lengths,
            stable_linear_quantities=stable_linear_quantities,
            name_key=make_table_key if native_table_names else str.casefold,
        )
    )

    # 3. Zone areas (room square footage)
    items.extend(
        _measure_zone_areas(zones, factor=factor, unit=unit, round_room_areas=round_room_areas)
    )

    # 4. Entity counts per layer
    items.extend(_count_by_layer(context))

    return TakeoffReport(
        items=items,
        warnings=[
            *zones.warnings,
            *(
                f"{i.source_layer}: {i.notes}"
                for i in items
                if isinstance(i, IncompleteLinearTakeoff)
            ),
        ],
        total_items=len(items),
        zone_count=zones.zone_count,
        entity_count=context.entity_count,
    )


def takeoff_zone_tolerance(context: DrawingContext, join_mm: float | None) -> float:
    if join_mm is None:
        return 0.5
    if not math.isfinite(join_mm) or join_mm <= 0:
        raise ValueError("Room join tolerance in millimeters must be positive and finite")
    tolerance = join_mm * conversion_factor(DrawingUnit.MILLIMETERS, context.drawing_unit)
    if not math.isfinite(tolerance) or tolerance <= 0 or not math.isfinite(1.0 / tolerance):
        raise ValueError("Room join tolerance exceeds the numeric range of the drawing units")
    return tolerance


def _table_named_context(context: DrawingContext) -> DrawingContext:
    """Resolve entity references to the declared layer and block spellings for aggregation."""
    layers = {make_table_key(layer.name): layer.name for layer in context.layers}
    blocks = {make_table_key(name): name for name in context.blocks}
    entities = []
    for entity in context.entities:
        # Undeclared names still use DXF identity; show their first observed spelling.
        layer = layers.setdefault(make_table_key(entity.layer), entity.layer)
        block = entity.block_name
        if block:
            block = blocks.setdefault(make_table_key(block), block)
        if layer != entity.layer or block != entity.block_name:
            entity = entity.model_copy(update={"layer": layer, "block_name": block})
        entities.append(entity)
    return context.model_copy(update={"entities": entities})


def _count_symbols(context: DrawingContext) -> list[TakeoffReportItem]:
    """Count INSERT blocks by block name."""
    items: list[TakeoffReportItem] = []
    by_block: dict[str, list[EntityRef]] = {}

    for entity in context.entities:
        if entity.entity_type != EntityType.INSERT:
            continue
        if not entity.block_name:
            continue
        by_block.setdefault(entity.block_name, []).append(entity)

    for block_name, entities in sorted(by_block.items()):
        layers = sorted({e.layer for e in entities})
        handles = [e.handle for e in entities]
        items.append(
            TakeoffReportItem(
                name=block_name,
                category=TakeoffCategory.SYMBOL,
                quantity=sum(placement_count(entity) for entity in entities),
                unit="ea",
                source_layer=layers[0] if layers else None,
                entity_handles=handles,
                notes=f"Block inserts across {len(layers)} layer(s)",
            )
        )

    return items


def is_measured_path(
    entity: EntityRef, linear_types: frozenset[EntityType], *, spatial_lengths: bool
) -> bool:
    if entity.entity_type not in linear_types:
        return False
    if entity.entity_type == EntityType.SPLINE:
        # Fit-only entities and older reader caches lack a native definition.
        return bool(entity.attributes.get("spline_knots"))
    if entity.entity_type == EntityType.ELLIPSE:
        # Older cached reader contexts did not retain the native sweep.
        return "start_param" in entity.attributes and "end_param" in entity.attributes
    if entity.entity_type == EntityType.POLYLINE:
        return entity.attributes.get("polyline_plane") in ("horizontal", "tilted") or (
            spatial_lengths and entity.attributes.get("spatial_polyline") is True
        )
    return True


def round_takeoff_quantity(native_total: float, *, factor: float = 1.0) -> Decimal:
    """Resolve a midpoint to the even hundredth within the precision of a published total."""
    total = native_total * factor
    if math.ulp(total) < 0.005:
        low = math.nextafter(native_total, -math.inf)
        high = math.nextafter(native_total, math.inf)
        if factor != 1.0:
            # Conversion rounds a second time. Carry the native interval into the output unit.
            low = math.nextafter(low * factor, -math.inf)
            high = math.nextafter(high * factor, math.inf)
        if high - low < 0.01:
            lower, upper = round(low, 2), round(high, 2)
            if lower != upper:
                midpoint = (Decimal(str(lower)) + Decimal(str(upper))) / 2
                return midpoint.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
    return Decimal(str(round(total, 2)))


def _measure_linear(
    context: DrawingContext,
    *,
    factor: float = 1.0,
    unit: str | None = None,
    full_evidence: bool = False,
    linear_types: frozenset[EntityType] = PATH_TYPES,
    spatial_lengths: bool = True,
    stable_linear_quantities: bool = True,
    name_key: Callable[[str], str] = make_table_key,
) -> list[TakeoffItem]:
    """Measure each layer, retaining incomplete scopes and their source geometry."""
    items: list[TakeoffItem] = []
    missing: dict[str, list[UnmeasuredPath]] = {}
    partial: dict[str, list[TakeoffReportItem]] = {}
    layer_lengths: dict[str, list[float]] = {}
    layer_handles: dict[str, list[str]] = {}

    # Allocate 0.0005 output units per layer before rounding its total to two
    # decimal places. Unrelated layers do not consume its precision allowance.
    spline_counts = Counter(
        name_key(e.layer)
        for e in context.entities
        if e.entity_type == EntityType.SPLINE and e.attributes.get("spline_knots")
    )
    for entity in context.entities:
        length = None
        if is_measured_path(entity, linear_types, spatial_lengths=spatial_lengths):
            if entity.entity_type == EntityType.SPLINE:
                tolerance = 0.0005 / (factor * spline_counts[name_key(entity.layer)])
                length = spline_length(entity, tolerance)
            else:
                length = _entity_length(entity, spatial_lengths=spatial_lengths)
        if length is None:
            if (
                entity.entity_type == EntityType.SPLINE
                or (
                    entity.entity_type == EntityType.POLYLINE
                    and entity.attributes.get("polyline_is_path")
                )
                or (entity.entity_type == EntityType.ELLIPSE and entity.entity_type in linear_types)
            ):
                missing.setdefault(name_key(entity.layer), []).append(
                    UnmeasuredPath(
                        handle=entity.handle, entity_type=entity.entity_type, layer=entity.layer
                    )
                )
            continue
        if not math.isfinite(length):
            raise ValueError(f"{entity.handle}: non-finite path length")
        if length <= 0:
            continue

        layer_lengths.setdefault(entity.layer, []).append(length)
        layer_handles.setdefault(entity.layer, []).append(entity.handle)

    for layer, lengths in sorted(layer_lengths.items()):
        if stable_linear_quantities:
            quantity = float(round_takeoff_quantity(math.fsum(lengths), factor=factor))
        else:
            # Versions 1–16 added each path in source order.
            quantity = round(reduce(add, lengths, 0.0) * factor, 2)
        handles = layer_handles.get(layer, [])
        key = name_key(layer)
        item = TakeoffReportItem(
            name=f"Linear on '{layer}'",
            category=TakeoffCategory.LINEAR,
            quantity=quantity,
            unit=unit or "drawing_units",
            source_layer=layer,
            entity_handles=handles if full_evidence or key in missing else handles[:20],
            notes=f"{len(handles)} segment(s)",
        )
        if key in missing:
            partial.setdefault(key, []).append(item)
        else:
            items.append(item)

    for key, paths in sorted(missing.items()):
        layer = paths[0].layer
        measured = partial.get(key, [])
        kinds = ", ".join(
            f"{count} {kind}"
            for kind, count in sorted(Counter(p.entity_type.value for p in paths).items())
        )
        items.append(
            IncompleteLinearTakeoff(
                name=f"Linear on '{layer}'",
                unit=unit or "drawing_units",
                source_layer=layer,
                entity_handles=[h for item in measured for h in item.entity_handles]
                + [p.handle for p in paths],
                measured_items=measured,
                unmeasured_paths=paths,
                notes=f"Length unavailable. Unmeasured paths: {kinds}.",
            )
        )
    return items


def _measure_zone_areas(
    zones: ZoneDetectionResult,
    *,
    factor: float = 1.0,
    unit: str | None = None,
    round_room_areas: bool = True,
) -> list[TakeoffReportItem]:
    """Extract area measurements from detected zones."""
    items: list[TakeoffReportItem] = []

    for zone in zones.zones:
        zone_type = zone.inferred_type or "unknown"
        suffix = f" {unit}" if unit else ""
        notes = f"Perimeter: {zone.perimeter * factor:.1f}{suffix}"
        if zone.centroid.z is not None:
            notes += f", floor elevation {zone.centroid.z * factor:.12g}{suffix}"
        if zone.wall_geometry == "native":
            notes += ", measured on native wall coordinates"
        elif zone.wall_geometry == "join_grid":
            notes += ", measured on the wall join grid"
        if zone.classification_basis:
            notes += f", type basis: {zone.classification_basis}"
            if zone.label_handles:
                notes += f" (text handles: {', '.join(zone.label_handles)})"
        area = zone.area * factor**2
        items.append(
            TakeoffReportItem(
                name=f"{zone_type.replace('_', ' ').title()} ({zone.zone_id[:8]})",
                category=TakeoffCategory.AREA,
                quantity=round(area, 2) if round_room_areas else area,
                unit=f"sq_{unit or 'drawing_units'}",
                zone_id=zone.zone_id,
                entity_handles=zone.source_handles,
                notes=notes,
            )
        )

    return items


def _count_by_layer(context: DrawingContext) -> list[TakeoffReportItem]:
    """Count non-INSERT entities per layer."""
    items: list[TakeoffReportItem] = []
    layer_counts: Counter[str] = Counter()
    layer_handles: dict[str, list[str]] = {}

    for entity in context.entities:
        if entity.entity_type == EntityType.INSERT:
            continue
        layer_counts[entity.layer] += 1
        layer_handles.setdefault(entity.layer, []).append(entity.handle)

    for layer, count in layer_counts.most_common():
        if count < 2:
            continue
        handles = layer_handles.get(layer, [])
        items.append(
            TakeoffReportItem(
                name=f"Entities on '{layer}'",
                category=TakeoffCategory.COUNT,
                quantity=count,
                unit="ea",
                source_layer=layer,
                entity_handles=handles[:20],
            )
        )

    return items


def _entity_length(entity: EntityRef, *, spatial_lengths: bool = True) -> float:
    """Compute the length of supported DXF path geometry."""
    if entity.entity_type == EntityType.LINE:
        points = entity_points(entity)
        if len(points) < 2:
            return 0.0
        first, last = points[:2]
        if spatial_lengths:
            return _spatial_distance(first, last)
        return math.hypot(last.x - first.x, last.y - first.y)
    if entity.entity_type == EntityType.POLYLINE and entity.attributes.get("spatial_polyline"):
        points = entity_points(entity)
        if entity_is_closed(entity) and points:
            points.append(points[0])
        return math.fsum(_spatial_distance(a, b) for a, b in pairwise(points))
    if entity.entity_type in (EntityType.LWPOLYLINE, EntityType.POLYLINE):
        return _polyline_length(entity)
    if entity.entity_type == EntityType.ELLIPSE:
        data = entity.attributes
        return ellipse_length(
            data["major_axis"], data["ratio"], data["start_param"], data["end_param"]
        )
    if entity.entity_type in (EntityType.ARC, EntityType.CIRCLE):
        geometry = entity.geometry
        radius = geometry.radius if geometry else entity.attributes.get("radius")
        if radius is None or not math.isfinite(radius) or radius < 0:
            raise ValueError(f"{entity.handle}: missing or invalid circular path radius")
        if entity.entity_type == EntityType.CIRCLE:
            return math.tau * radius
        start = geometry.start_angle if geometry else entity.attributes.get("start_angle")
        end = geometry.end_angle if geometry else entity.attributes.get("end_angle")
        if start is None or end is None or not math.isfinite(start) or not math.isfinite(end):
            raise ValueError(f"{entity.handle}: missing or invalid ARC sweep angles")
        return radius * math.radians(arc_angle_span_deg(start, end))
    return 0.0


def _spatial_distance(start: Point2D, end: Point2D) -> float:
    return math.hypot(end.x - start.x, end.y - start.y, (end.z or 0.0) - (start.z or 0.0))


def _polyline_length(entity: EntityRef) -> float:
    """Compute total length of a LWPOLYLINE from its vertices."""
    vertices = entity_points(entity)
    return polyline_length(vertices, entity.attributes.get("bulges", ()), entity_is_closed(entity))
