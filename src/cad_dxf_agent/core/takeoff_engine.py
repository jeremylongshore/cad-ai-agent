"""Takeoff engine — automated quantity extraction from drawings.

Orchestrates zone areas, symbol counts, linear measurements, and
block counts into a structured TakeoffReport. Deterministic (no LLM).

Public API:
    generate_takeoff(context, zones=None) -> TakeoffReport
"""

from __future__ import annotations

import math
from collections import Counter

from ezdxf.math import arc_angle_span_deg

from cad_dxf_agent.core.units import DrawingUnitMismatchError, conversion_factor
from cad_dxf_agent.core.zone_detector import detect_zones
from cad_dxf_agent.models.cad_schema import DrawingContext, DrawingUnit, EntityRef, EntityType
from cad_dxf_agent.models.takeoff_schema import (
    TakeoffCategory,
    TakeoffReport,
    TakeoffReportItem,
)
from cad_dxf_agent.models.zone_schema import ZoneDetectionResult

from .block_quantities import placement_count
from .entity_geometry import entity_is_closed, entity_points
from .pdf_classifier import pdf_takeoff_review
from .polyline_geometry import polyline_length

PATH_TYPES = frozenset(
    {EntityType.LINE, EntityType.LWPOLYLINE, EntityType.POLYLINE, EntityType.ARC, EntityType.CIRCLE}
)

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
) -> TakeoffReport:
    """Generate a comprehensive takeoff report from a drawing.

    Args:
        context: Drawing context with entities.
        zones: Pre-computed zone detection for this context, if available.
        unit: Physical output unit for model space. Omit for the native all-layout report.
        join_mm: Room boundary tolerance in millimeters. Defaults to 0.5 native units.
        full_evidence: Include every contributing linear handle in the report.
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
        # Paper-space geometry describes printed sheets and may have a different scale.
        if any(entity.space != "Model" for entity in context.entities):
            context = DrawingContext(
                file_path=context.file_path,
                drawing_unit=context.drawing_unit,
                layers=context.layers,
                entities=[entity for entity in context.entities if entity.space == "Model"],
            )
            zones = None

    if zones is None:
        zones = detect_zones(
            context,
            tolerance=takeoff_zone_tolerance(context, join_mm),
            replay_legacy_schedule=EntityType.POLYLINE not in linear_types,
        )

    items: list[TakeoffReportItem] = []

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
        )
    )

    # 3. Zone areas (room square footage)
    items.extend(_measure_zone_areas(zones, factor=factor, unit=unit))

    # 4. Entity counts per layer
    items.extend(_count_by_layer(context))

    return TakeoffReport(
        items=items,
        warnings=zones.warnings,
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


def is_measured_path(entity: EntityRef, linear_types: frozenset[EntityType]) -> bool:
    plane = entity.attributes.get("polyline_plane")
    if entity.entity_type == EntityType.POLYLINE and plane not in ("horizontal", "tilted"):
        return False
    return entity.entity_type in linear_types


def _measure_linear(
    context: DrawingContext,
    *,
    factor: float = 1.0,
    unit: str | None = None,
    full_evidence: bool = False,
    linear_types: frozenset[EntityType] = PATH_TYPES,
) -> list[TakeoffReportItem]:
    """Measure drawn path length per layer."""
    items: list[TakeoffReportItem] = []
    layer_lengths: dict[str, float] = {}
    layer_handles: dict[str, list[str]] = {}

    for entity in context.entities:
        if not is_measured_path(entity, linear_types):
            continue
        length = _entity_length(entity)
        if length <= 0:
            continue

        layer_lengths[entity.layer] = layer_lengths.get(entity.layer, 0) + length
        layer_handles.setdefault(entity.layer, []).append(entity.handle)

    for layer, total_length in sorted(layer_lengths.items()):
        handles = layer_handles.get(layer, [])
        items.append(
            TakeoffReportItem(
                name=f"Linear on '{layer}'",
                category=TakeoffCategory.LINEAR,
                quantity=round(total_length * factor, 2),
                unit=unit or "drawing_units",
                source_layer=layer,
                entity_handles=handles if full_evidence else handles[:20],
                notes=f"{len(handles)} segment(s)",
            )
        )

    return items


def _measure_zone_areas(
    zones: ZoneDetectionResult, *, factor: float = 1.0, unit: str | None = None
) -> list[TakeoffReportItem]:
    """Extract area measurements from detected zones."""
    items: list[TakeoffReportItem] = []

    for zone in zones.zones:
        zone_type = zone.inferred_type or "unknown"
        items.append(
            TakeoffReportItem(
                name=f"{zone_type.replace('_', ' ').title()} ({zone.zone_id[:8]})",
                category=TakeoffCategory.AREA,
                quantity=round(zone.area * factor**2, 2),
                unit=f"sq_{unit or 'drawing_units'}",
                zone_id=zone.zone_id,
                entity_handles=zone.source_handles,
                notes=f"Perimeter: {zone.perimeter * factor:.1f}" + (f" {unit}" if unit else ""),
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


def _entity_length(entity: EntityRef) -> float:
    """Compute the length of supported DXF path geometry."""
    if entity.entity_type == EntityType.LINE:
        return _line_length(entity)
    if entity.entity_type in (EntityType.LWPOLYLINE, EntityType.POLYLINE):
        return _polyline_length(entity)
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


def _line_length(entity: EntityRef) -> float:
    """Compute length of a LINE entity from start/end points."""
    points = entity_points(entity)
    if len(points) < 2:
        return 0.0
    dx = points[1].x - points[0].x
    dy = points[1].y - points[0].y
    return math.hypot(dx, dy)


def _polyline_length(entity: EntityRef) -> float:
    """Compute total length of a LWPOLYLINE from its vertices."""
    vertices = entity_points(entity)
    return polyline_length(vertices, entity.attributes.get("bulges", ()), entity_is_closed(entity))
