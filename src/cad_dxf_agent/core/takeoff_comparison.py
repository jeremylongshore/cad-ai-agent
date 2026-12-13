"""Reconcile measured model-space quantities across two immutable DXF revisions."""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from ..models.cad_schema import EntityType
from ..models.takeoff_schema import (
    IncompleteLinearTakeoff,
    TakeoffCategory,
    TakeoffReportItem,
    UnmeasuredPath,
)
from .dxf_reader import load_dxf
from .pdf_classifier import pdf_takeoff_review
from .sheet_manifest import drawing_snapshot
from .takeoff_engine import (
    DEFAULT_JOIN_MM,
    generate_takeoff,
    is_measured_path,
    takeoff_zone_tolerance,
)
from .zone_detector import detect_zones

MeasurementVersion = Literal[1, 2, 3, 4, 5, 6, 7, 8, 9]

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
}

DeltaStatus = Literal["added", "removed", "changed", "unchanged", "review"]


class QuantitySource(BaseModel):
    filename: str
    sha256: str
    layout: str = "Model"
    drawing_unit: str
    excluded_paper_entities: int
    unmeasured_model_entities: dict[str, int]
    unsupported_types_in_file: list[str]
    room_warnings: list[str]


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


class TakeoffComparison(BaseModel):
    # Schedules without an explicit version used the original line/polyline rules.
    version: MeasurementVersion = 1
    unit: str
    join_mm: float
    before: QuantitySource
    after: QuantitySource
    rows: list[IncompleteLinearDelta | QuantityDelta]


def _measure(
    path: Path, unit: str, join_mm: float, version: MeasurementVersion
) -> tuple[QuantitySource, list[TakeoffReportItem], dict[str, list[UnmeasuredPath]]]:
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
    try:
        tolerance = takeoff_zone_tolerance(model, join_mm)
        zones = detect_zones(
            model,
            tolerance=tolerance,
            replay_legacy_schedule=EntityType.POLYLINE not in linear_types,
            separate_elevations=version >= 5,
            legacy_room_evidence=version < 8,
        )
        report = generate_takeoff(
            model,
            zones=zones,
            unit=unit,
            full_evidence=True,
            linear_types=linear_types,
            spatial_lengths=spatial_lengths,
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
    source = QuantitySource(
        filename=path.name,
        sha256=digest,
        drawing_unit=ctx.drawing_unit.name.lower(),
        excluded_paper_entities=len(ctx.entities) - len(model_entities),
        unmeasured_model_entities=dict(sorted(unmeasured.items())),
        unsupported_types_in_file=ctx.unsupported_entity_types,
        room_warnings=zones.warnings,
    )
    measured = []
    missing = {}
    for item in report.items:
        if isinstance(item, IncompleteLinearTakeoff):
            measured.extend(item.measured_items)
            if version >= 7:
                missing[item.source_layer.casefold()] = item.unmeasured_paths
        else:
            measured.append(item)
    return source, measured, missing


def _scope(item: TakeoffReportItem) -> str:
    if item.category == TakeoffCategory.LINEAR:
        return item.source_layer or ""
    if item.category == TakeoffCategory.SYMBOL:
        return item.name
    return "Detected room area"


def _group(
    items: list[TakeoffReportItem],
) -> dict[tuple[TakeoffCategory, str], list[TakeoffReportItem]]:
    groups: dict[tuple[TakeoffCategory, str], list[TakeoffReportItem]] = defaultdict(list)
    for item in items:
        if item.category in (TakeoffCategory.LINEAR, TakeoffCategory.SYMBOL, TakeoffCategory.AREA):
            groups[item.category, _scope(item).casefold()].append(item)
    return groups


def _sum(items: list[TakeoffReportItem]) -> Decimal:
    return sum((Decimal(str(item.quantity)) for item in items), Decimal(0))


def compare_takeoff(
    before: Path,
    after: Path,
    *,
    unit: str,
    join_mm: float = DEFAULT_JOIN_MM,
    version: MeasurementVersion = 9,
) -> TakeoffComparison:
    first, before_items, before_missing = _measure(before, unit, join_mm, version)
    second, after_items, after_missing = _measure(after, unit, join_mm, version)
    old, new = _group(before_items), _group(after_items)
    keys = old.keys() | new.keys()
    keys.update(
        (TakeoffCategory.LINEAR, layer) for layer in before_missing.keys() | after_missing.keys()
    )
    if first.room_warnings or second.room_warnings:
        keys.add((TakeoffCategory.AREA, "detected room area"))
    rows: list[IncompleteLinearDelta | QuantityDelta] = []
    for category, key in sorted(keys):
        left, right = old.get((category, key), []), new.get((category, key), [])
        missing_left = before_missing.get(key, []) if category == TakeoffCategory.LINEAR else []
        missing_right = after_missing.get(key, []) if category == TakeoffCategory.LINEAR else []
        example = right or left
        scope = _scope(example[0]) if example else "Detected room area"
        quantity_unit = example[0].unit if example else f"sq_{unit}"
        if missing_right or missing_left:
            scope = (missing_right or missing_left)[0].layer
            quantity_unit = unit
        old_value = (
            None
            if missing_left or category == TakeoffCategory.AREA and first.room_warnings
            else _sum(left)
        )
        new_value = (
            None
            if missing_right or category == TakeoffCategory.AREA and second.room_warnings
            else _sum(right)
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
        rows.append(row)
    return TakeoffComparison(
        version=version, unit=unit, join_mm=join_mm, before=first, after=second, rows=rows
    )
