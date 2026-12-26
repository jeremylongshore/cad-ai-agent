"""Reconcile measured model-space quantities across two immutable DXF revisions."""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Literal

from ezdxf.lldxf.validator import make_table_key
from pydantic import BaseModel, ConfigDict, Field

from ..models.cad_schema import DrawingUnit, EntityType
from ..models.takeoff_schema import (
    IncompleteLinearTakeoff,
    TakeoffCategory,
    TakeoffReportItem,
    UnmeasuredPath,
)
from ..models.zone_schema import DetectedZone, UnresolvedRoomBoundary
from .crs import validate_crs_units
from .dxf_reader import load_dxf
from .pdf_classifier import pdf_takeoff_review
from .sheet_manifest import drawing_snapshot
from .takeoff_engine import (
    DEFAULT_JOIN_MM,
    TAKEOFF_UNITS,
    generate_takeoff,
    is_measured_path,
    round_takeoff_quantity,
    takeoff_zone_tolerance,
)
from .units import conversion_factor
from .zone_detector import detect_zones

MeasurementVersion = Literal[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19]

# Freeze the entities measured by each published schedule format for source verification.
_V1_PATHS = frozenset({EntityType.LINE, EntityType.LWPOLYLINE})
_V3_PATHS = _V1_PATHS | {EntityType.POLYLINE, EntityType.ARC, EntityType.CIRCLE}
_V6_PATHS = _V3_PATHS | {EntityType.ELLIPSE}
_VERSION_PATHS: dict[MeasurementVersion, frozenset[EntityType]] = {
    1: _V1_PATHS,
    2: _V1_PATHS | {EntityType.ARC, EntityType.CIRCLE},
    3: _V3_PATHS,
    4: _V3_PATHS,
    5: _V3_PATHS,
    6: _V6_PATHS,
    7: _V6_PATHS,
    8: _V6_PATHS,
    9: _V6_PATHS | {EntityType.SPLINE},
    10: _V6_PATHS | {EntityType.SPLINE},
    11: _V6_PATHS | {EntityType.SPLINE},
    12: _V6_PATHS | {EntityType.SPLINE},
    13: _V6_PATHS | {EntityType.SPLINE},
    14: _V6_PATHS | {EntityType.SPLINE},
    15: _V6_PATHS | {EntityType.SPLINE},
    16: _V6_PATHS | {EntityType.SPLINE},
    17: _V6_PATHS | {EntityType.SPLINE},
    18: _V6_PATHS | {EntityType.SPLINE},
    19: _V6_PATHS | {EntityType.SPLINE},
}

DeltaStatus = Literal["added", "removed", "changed", "unchanged", "review"]


class SourceUnitConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    unit: Literal["mm", "cm", "m", "in", "ft", "yd"]
    basis: str = Field(min_length=1, max_length=500)


class QuantitySource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str
    sha256: str
    layout: str = "Model"
    drawing_unit: str
    excluded_paper_entities: int
    unmeasured_model_entities: dict[str, int]
    unsupported_types_in_file: list[str]
    room_warnings: list[str]


class RoomReviewSource(QuantitySource):
    unresolved_boundaries: list[UnresolvedRoomBoundary]


class ConfirmedUnitSource(RoomReviewSource):
    unit_confirmation: SourceUnitConfirmation


class QuantityDelta(BaseModel):
    row_id: str
    category: TakeoffCategory
    scope: str
    unit: str
    before: float | None
    after: float | None
    delta: float | None
    status: DeltaStatus
    before_items: list[TakeoffReportItem]
    after_items: list[TakeoffReportItem]


class IncompleteLinearDelta(QuantityDelta):
    # Separate variant so historical schedule digests retain their original fields.
    before_unmeasured_paths: list[UnmeasuredPath]
    after_unmeasured_paths: list[UnmeasuredPath]


class FloorAreaDelta(QuantityDelta):
    floor_elevation_mm: float


ScheduleRow = FloorAreaDelta | IncompleteLinearDelta | QuantityDelta


class TakeoffComparison(BaseModel):
    # Schedules without an explicit version used the original line/polyline rules.
    version: MeasurementVersion = 1
    unit: str
    join_mm: float
    before: ConfirmedUnitSource | RoomReviewSource | QuantitySource
    after: ConfirmedUnitSource | RoomReviewSource | QuantitySource
    rows: list[ScheduleRow]


def _floor_levels(zones: list[DetectedZone], unit: DrawingUnit) -> dict[str, float]:
    """Index detected rooms by physical WCS height, suppressing unit-conversion noise."""
    factor = conversion_factor(unit, DrawingUnit.MILLIMETERS)
    levels = {}
    native_heights: dict[float, float] = {}
    for zone in zones:
        z = zone.centroid.z or 0.0
        level = float(format(z * factor, ".12g"))
        if not math.isfinite(level) or native_heights.setdefault(level, z) != z:
            raise ValueError(
                "Floor elevations cannot be distinguished in millimeters. "
                "Review the floor-area total."
            )
        levels[zone.zone_id] = level
    return levels


def _measure(
    path: Path,
    unit: str,
    join_mm: float,
    version: MeasurementVersion,
    confirmation: SourceUnitConfirmation | None,
) -> tuple[
    QuantitySource, list[TakeoffReportItem], dict[str, list[UnmeasuredPath]], dict[str, float]
]:
    linear_types = _VERSION_PATHS[version]
    spatial_lengths = version >= 4
    if path.suffix.lower() != ".dxf":
        raise ValueError(f"{path.name}: quantity comparison requires a model-space DXF")
    with drawing_snapshot(path) as (snapshot, digest):
        ctx = load_dxf(snapshot)
    if review := pdf_takeoff_review(ctx.metadata):
        raise ValueError(f"{path.name}: {review}")
    model_entities = [e for e in ctx.entities if e.space == "Model"]
    model = ctx.model_copy(update={"entities": model_entities})
    if confirmation is not None:
        if ctx.metadata["insunits"] != 0:
            raise ValueError(f"{path.name}: confirm units only when $INSUNITS is missing or zero")
        model.drawing_unit = TAKEOFF_UNITS[confirmation.unit]
        validate_crs_units(model.crs, model.drawing_unit)
    elif model.drawing_unit == DrawingUnit.UNITLESS and ctx.metadata["insunits"] == 0:
        raise ValueError(
            f"{path.name}: $INSUNITS is missing or zero. Confirm the source unit "
            "using a known physical dimension before measuring."
        )
    try:
        tolerance = takeoff_zone_tolerance(model, join_mm)
        zones = detect_zones(
            model,
            tolerance=tolerance,
            replay_legacy_schedule=EntityType.POLYLINE not in linear_types,
            separate_elevations=version >= 5,
            legacy_room_evidence=version < 8,
            validate_room_boundaries=version >= 11,
            join_open_polylines=version >= 12,
            measure_native_walls=version >= 13,
            trace_native_arcs=version >= 19,
        )
        report = generate_takeoff(
            model,
            zones=zones,
            unit=unit,
            full_evidence=True,
            linear_types=linear_types,
            spatial_lengths=spatial_lengths,
            native_table_names=version >= 14,
            round_room_areas=version < 15,
            stable_linear_quantities=version >= 17,
        )
    except ValueError as exc:
        raise ValueError(f"{path.name}: {exc}") from exc
    unresolved = {
        p.handle
        for item in report.items
        if isinstance(item, IncompleteLinearTakeoff)
        for p in item.unmeasured_paths
    }
    unmeasured = Counter(
        e.entity_type.value
        for e in model_entities
        if e.entity_type != EntityType.INSERT
        and (
            e.handle in unresolved
            or not is_measured_path(e, linear_types, spatial_lengths=spatial_lengths)
        )
    )
    levels: dict[str, float] = {}
    warnings = list(zones.warnings)
    if version >= 10 and not warnings:
        try:
            levels = _floor_levels(zones.zones, model.drawing_unit)
        except ValueError as exc:
            warnings.append(str(exc))
    source = QuantitySource(
        filename=path.name,
        sha256=digest,
        drawing_unit=model.drawing_unit.name.lower(),
        excluded_paper_entities=len(ctx.entities) - len(model_entities),
        unmeasured_model_entities=dict(sorted(unmeasured.items())),
        unsupported_types_in_file=ctx.unsupported_entity_types,
        room_warnings=warnings,
    )
    if confirmation is not None:
        source = ConfirmedUnitSource(
            **source.model_dump(),
            unresolved_boundaries=zones.unresolved_boundaries,
            unit_confirmation=confirmation,
        )
    elif zones.unresolved_boundaries:
        source = RoomReviewSource(
            **source.model_dump(), unresolved_boundaries=zones.unresolved_boundaries
        )
    measured = []
    missing = {}
    name_key = make_table_key if version >= 14 else str.casefold
    for item in report.items:
        if isinstance(item, IncompleteLinearTakeoff):
            measured.extend(item.measured_items)
            if version >= 7:
                missing[name_key(item.source_layer)] = item.unmeasured_paths
        else:
            measured.append(item)
    return source, measured, missing, levels


def _scope(item: TakeoffReportItem) -> str:
    if item.category == TakeoffCategory.LINEAR:
        return item.source_layer or ""
    if item.category == TakeoffCategory.SYMBOL:
        return item.name
    return "Detected room area"


def _group(
    items: list[TakeoffReportItem], levels: dict[str, float] | None, name_key: Callable[[str], str]
) -> dict[tuple[TakeoffCategory, str | float], list[TakeoffReportItem]]:
    groups: dict[tuple[TakeoffCategory, str | float], list[TakeoffReportItem]] = defaultdict(list)
    for item in items:
        if item.category in (TakeoffCategory.LINEAR, TakeoffCategory.SYMBOL, TakeoffCategory.AREA):
            key: str | float = name_key(_scope(item))
            if levels is not None and item.category == TakeoffCategory.AREA:
                if item.zone_id is None:
                    raise ValueError("Detected room has no zone ID")
                key = levels[item.zone_id]
            groups[item.category, key].append(item)
    return groups


def _sum(items: list[TakeoffReportItem], version: MeasurementVersion) -> Decimal:
    if version >= 15 and items and items[0].category == TakeoffCategory.AREA:
        # Floor totals are the quantities issued to the reviewer. Round once on each side.
        total = math.fsum(item.quantity for item in items)
        if version >= 16:
            return round_takeoff_quantity(total)
        return Decimal(str(round(total, 2)))
    return sum((Decimal(str(item.quantity)) for item in items), Decimal(0))


def compare_takeoff(
    before: Path,
    after: Path,
    *,
    unit: str,
    join_mm: float = DEFAULT_JOIN_MM,
    version: MeasurementVersion | None = None,
    before_confirmation: SourceUnitConfirmation | None = None,
    after_confirmation: SourceUnitConfirmation | None = None,
) -> TakeoffComparison:
    confirmed = before_confirmation is not None or after_confirmation is not None
    if version is None:
        version = 19
    if version < 19 and (version == 18) != confirmed:
        raise ValueError("Source unit confirmations require measurement version 18 or later")
    first, before_items, before_missing, before_levels = _measure(
        before, unit, join_mm, version, before_confirmation
    )
    second, after_items, after_missing, after_levels = _measure(
        after, unit, join_mm, version, after_confirmation
    )
    split_floors = version >= 10 and not (first.room_warnings or second.room_warnings)
    name_key = make_table_key if version >= 14 else str.casefold
    old = _group(before_items, before_levels if split_floors else None, name_key)
    new = _group(after_items, after_levels if split_floors else None, name_key)
    keys = old.keys() | new.keys()
    keys.update(
        (TakeoffCategory.LINEAR, layer) for layer in before_missing.keys() | after_missing.keys()
    )
    if first.room_warnings or second.room_warnings:
        keys.add((TakeoffCategory.AREA, "detected room area"))
    rows: list[ScheduleRow] = []
    for category, key in sorted(keys):
        left, right = old.get((category, key), []), new.get((category, key), [])
        missing_left = (
            before_missing.get(key, [])
            if category == TakeoffCategory.LINEAR and isinstance(key, str)
            else []
        )
        missing_right = (
            after_missing.get(key, [])
            if category == TakeoffCategory.LINEAR and isinstance(key, str)
            else []
        )
        example = right or left
        scope = _scope(example[0]) if example else "Detected room area"
        if category == TakeoffCategory.AREA and version >= 19:
            scope = "Enclosed area"
        if isinstance(key, float):
            display_z = key * conversion_factor(DrawingUnit.MILLIMETERS, TAKEOFF_UNITS[unit])
            prefix = "Enclosed area" if version >= 19 else "Room area"
            scope = f"{prefix} at elevation {display_z:.12g} {unit}"
        quantity_unit = example[0].unit if example else f"sq_{unit}"
        if missing_right or missing_left:
            scope = (missing_right or missing_left)[0].layer
            quantity_unit = unit
        old_value = (
            None
            if missing_left or category == TakeoffCategory.AREA and first.room_warnings
            else _sum(left, version)
        )
        new_value = (
            None
            if missing_right or category == TakeoffCategory.AREA and second.room_warnings
            else _sum(right, version)
        )
        diff = None if old_value is None or new_value is None else new_value - old_value
        status: DeltaStatus
        if diff is None:
            status = "review"
        elif not left:
            status = "added"
        elif not right:
            status = "removed"
        else:
            status = "changed" if diff else "unchanged"
        identity = json.dumps(
            ["takeoff-v1", "Model", category.value, key], ensure_ascii=False
        ).encode()
        row = QuantityDelta(
            row_id=hashlib.sha256(identity).hexdigest(),
            category=category,
            scope=scope,
            unit=quantity_unit,
            before=float(old_value) if old_value is not None else None,
            after=float(new_value) if new_value is not None else None,
            delta=float(diff) if diff is not None else None,
            status=status,
            before_items=left,
            after_items=right,
        )
        if missing_left or missing_right:
            row = IncompleteLinearDelta(
                **row.model_dump(),
                before_unmeasured_paths=missing_left,
                after_unmeasured_paths=missing_right,
            )
        if isinstance(key, float):
            row = FloorAreaDelta(**row.model_dump(), floor_elevation_mm=key)
        rows.append(row)
    return TakeoffComparison(
        version=version, unit=unit, join_mm=join_mm, before=first, after=second, rows=rows
    )
