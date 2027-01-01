"""Regenerate verified planar dimensions once per approved native edit."""

from __future__ import annotations

import math
from contextlib import ExitStack
from pathlib import Path

import ezdxf
from ezdxf.blkrefs import BlockReferenceCounter
from ezdxf.entities import Circle, Dimension, Line, LWPolyline, Polyline
from ezdxf.lldxf.const import DIM_ORDINATE
from ezdxf.lldxf.types import DXFVertex
from ezdxf.math import Vec3

from ..models.config_schema import RuleConfig
from ..models.dimensions import (
    ArcCenter,
    DimensionReport,
    DimensionRow,
    DimensionUpdate,
    PolylineEndpoint,
)
from ..models.ops_schema import ChangeSet, OpType
from .dimension_forms import (
    ANGULAR,
    CIRCULAR,
    arc_limits,
    dimension_angle,
    linked_fields,
    native_measurement,
    update_angle,
    update_circle,
    update_ordinate,
)
from .dimension_graphics import check_graphics, dimension_renderer
from .dimension_links import association_tags, polyline_point
from .dimensions import definition_points, inspect_dimensions


class DimensionError(ValueError):
    """The edit cannot be delivered with consistent native dimensions."""


def edit_dependencies(doc, changeset: ChangeSet, digest: str) -> DimensionReport:
    transforms = {
        OpType.MOVE_ENTITY,
        OpType.SCALE_ENTITY,
        OpType.ROTATE_ENTITY,
        OpType.MIRROR_ENTITY,
    }
    return inspect_dimensions(
        doc,
        digest,
        edited=[
            op.target_handle
            for op in changeset.operations
            if op.target_handle and op.op_type in transforms
        ],
        deleted=[
            op.target_handle
            for op in changeset.operations
            if op.target_handle and op.op_type == OpType.DELETE_ENTITY
        ],
    )


def affected(report: DimensionReport) -> list[DimensionRow]:
    return [row for row in report.dimensions if row.changed_sources]


def orphaned_drivers(doc, report: DimensionReport) -> set[str]:
    """Unassigned records only block operations on their own sources."""
    if not report.unassigned_associations:
        return set()
    changes = set(report.edited) | set(report.deleted)
    unassigned = set(report.unassigned_associations)
    result = set()
    for h in changes:
        entity = doc.entitydb.get(h)
        if entity is not None and unassigned.intersection(entity.get_reactors()):
            result.add(h)
    for key in unassigned:
        obj = doc.entitydb[key]
        if hasattr(obj, "xtags") and obj.xtags.has_subclass("AcDbDimAssoc"):
            for code, source in obj.xtags.get_subclass("AcDbDimAssoc"):
                if code in (331, 332) and source in changes:
                    result.add(source)
    return result


def _problem(doc, row, counter, protected):
    if row.impact == "deleted":
        return "deleting a source would break its association"
    if row.relation != "linked":
        return f"{row.relation} association requires review"
    if row.handle in row.changed_sources:
        return "circular dimension reference"
    # Keep only the preflight advisory and text overrides. New warnings block edits.
    for reason in row.review:
        if reason not in {
            "Source will change. Dimension graphics may be stale",
            "Manual dimension text",
        }:
            return reason
    for handle in row.changed_sources:
        line = doc.entitydb.get(handle)
        if (
            not isinstance(line, (Line, Circle, LWPolyline, Polyline))
            or line.dxf.layer.upper() in protected
            or line.dxf.layer not in doc.layers
            or doc.layers.get(line.dxf.layer).is_locked()
        ):
            return f"protected or missing source {handle}"
    dim = doc.entitydb[row.handle]
    if dim.dxf.dimtype & 128 or dim.dxf.get("oblique_angle", 90) != 90:
        return "manual text position or oblique extension lines"
    if not row.graphics:
        return "unsupported dimension"
    if row.unit_format != (0 if dim.dimtype in ANGULAR else 2):
        return "only decimal unit formatting is supported"
    if not row.graphics.upper().startswith("*D") or counter.by_name(row.graphics) != 1:
        return "shared or non-dedicated graphics block"
    block = dim.get_geometry_block()
    if block.block.is_xref or block.block.is_xref_overlay:
        return "externally owned graphics"
    for item in (dim, *block):
        name = item.dxf.layer
        if name.upper() in protected or name not in doc.layers or doc.layers.get(name).is_locked():
            return f"protected or unavailable layer {name}"
    return None


def validate_drivers(doc, rows: list[DimensionRow], rules: RuleConfig, orphans: set[str]) -> None:
    if orphans:
        raise DimensionError(
            f"Dimension association has no verified owner for source {min(orphans)}."
        )
    if not rows:
        return
    protected = {s.upper() for s in rules.protected_layers}
    counter = BlockReferenceCounter(doc)
    for row in rows:
        if problem := _problem(doc, row, counter, protected):
            raise DimensionError(f"Dimension {row.handle} on {row.layout}: {problem}.")


def _point(doc, dim, pick) -> Vec3:
    line = doc.entitydb.get(pick.handle)
    if isinstance(pick, PolylineEndpoint):
        if not isinstance(line, (LWPolyline, Polyline)) or line.dxf.owner != dim.dxf.owner:
            raise DimensionError(f"Dimension {dim.dxf.handle} lost polyline {pick.handle}.")
        try:
            return polyline_point(line, pick)
        except ValueError as exc:
            raise DimensionError(f"Dimension {dim.dxf.handle}: {exc}.") from exc
    if not isinstance(line, (Line, Circle)) or not line.is_alive or line.dxf.owner != dim.dxf.owner:
        raise DimensionError(f"Dimension {dim.dxf.handle} lost source {pick.handle}.")
    return Vec3(line.dxf.get(pick.endpoint))


def _labels(dim):
    return [
        e.text if e.dxftype() == "MTEXT" else e.dxf.text
        for e in dim.get_geometry_block()
        if e.dxftype() in {"TEXT", "MTEXT"}
    ]


def _update_linear(dim, row, mask, points):
    moved = dict(zip(linked_fields(dim.dimtype, mask), points, strict=True))
    start = moved.get("defpoint2", dim.dxf.defpoint2)
    end = moved.get("defpoint3", dim.dxf.defpoint3)
    old = dim.dxf.defpoint2
    if any(p.z != 0 for p in (*points, old, dim.dxf.defpoint3, dim.dxf.defpoint)):
        raise DimensionError(f"Dimension {row.handle} requires a zero-elevation XY plane.")
    old_angle = dim.dxf.get("angle", 0.0)
    angle = (end - start).angle_deg if row.kind == "aligned" else old_angle
    axis = Vec3.from_deg_angle(angle)
    after = abs((end - start).dot(axis))
    if not math.isfinite(after) or after <= 1e-8:
        raise DimensionError(f"Dimension {row.handle} has a collapsed measurement.")
    # Preserve the signed perpendicular distance to the dimension line. An
    # aligned axis follows the new endpoints, a rotated linear axis stays fixed.
    offset = (dim.dxf.defpoint - old).dot(Vec3.from_deg_angle(old_angle).orthogonal())
    dim.dxf.defpoint = start + axis.orthogonal() * offset
    dim.dxf.defpoint2 = start
    dim.dxf.defpoint3 = end
    dim.dxf.angle = angle
    return after


def _rebuild(doc, row: DimensionRow) -> DimensionUpdate:
    dim = doc.entitydb[row.handle]
    link = row.associations[0]
    if link.flags is None:
        raise DimensionError(f"Dimension {row.handle} lacks a point mask.")
    endpoints = link.endpoints
    points = [_point(doc, dim, pick) for pick in endpoints]
    before = native_measurement(dim)
    angular = dim.dimtype in ANGULAR
    try:
        if dim.dimtype == DIM_ORDINATE:
            after = update_ordinate(dim, link.flags, points)
        elif angular:
            after = update_angle(dim, points)
        elif dim.dimtype in CIRCULAR:
            pick = endpoints[0]
            source = doc.entitydb[pick.handle]
            after = update_circle(dim, source, pick)
            if isinstance(pick, ArcCenter):
                endpoints = [arc_limits(source)]
        else:
            after = _update_linear(dim, row, link.flags, points)
    except DimensionError:
        raise
    except ValueError as exc:
        raise DimensionError(f"Dimension {row.handle}: {exc}.") from exc
    dim.dxf.actual_measurement = after
    tags = doc.entitydb[link.handle].xtags.get_subclass("AcDbDimAssoc")
    positions = [i for i, (code, _) in enumerate(tags) if code == 10]
    for index, point in zip(positions, points, strict=True):
        tags[index] = DXFVertex(10, point)

    # Reuse this dimension's dedicated block. Dimension.render() allocates a
    # fresh *D block on each call, leaving old anonymous blocks behind.
    block = dim.get_geometry_block()
    renderer = dimension_renderer(dim.override())
    renderer.render(block)
    renderer.finalize()
    if not math.isclose(renderer.measurement.raw_value, after, rel_tol=0, abs_tol=1e-8):
        raise DimensionError(f"Dimension {row.handle} rendered a different measurement.")
    labels = _labels(dim)
    if not labels or check_graphics(dim):
        raise DimensionError(f"Dimension {row.handle} could not reproduce its new graphics.")
    return DimensionUpdate(
        handle=row.handle,
        layout=row.layout,
        kind=row.kind,
        layer=row.layer,
        association=link.handle,
        endpoints=endpoints,
        points=[tuple(p) for p in points],
        anchor=tuple(dim.dxf.defpoint),
        angle=dimension_angle(dim),
        flags=link.flags,
        snaps=link.snaps,
        definition_points=definition_points(dim),
        measurement_unit="degrees" if angular else "drawing",
        graphics=dim.dxf.geometry,
        style=row.style,
        unit_format=row.unit_format,
        precision=row.precision,
        scale=row.scale,
        text=row.text,
        labels=labels,
        before=math.degrees(before) if angular else before,
        after=math.degrees(after) if angular else after,
    )


def _restore_graphics(block, items):
    block.delete_all_entities()
    for item in items:
        block.add_entity(item)


def regenerate(doc, rows: list[DimensionRow]) -> list[DimensionUpdate]:
    """Keep previous primitives alive until every dimension renders correctly."""
    updates = []
    retired = []
    with ExitStack() as rollback:
        for row in rows:
            try:
                dim = doc.entitydb[row.handle]
                tags = doc.entitydb[row.associations[0].handle].xtags.get_subclass("AcDbDimAssoc")
                rollback.callback(setattr, dim, "dxf", dim.dxf.copy(dim))
                rollback.callback(tags.__setitem__, slice(None), tags[:])
                block = dim.get_geometry_block()
                prior = list(block)
                for item in prior:
                    block.unlink_entity(item)
                rollback.callback(_restore_graphics, block, prior)
                retired.extend(prior)
                updates.append(_rebuild(doc, row))
            except DimensionError:
                raise
            except Exception as exc:
                raise DimensionError(f"Dimension {row.handle} failed native regeneration.") from exc
        rollback.pop_all()
    for item in retired:
        doc.entitydb.delete_entity(item)
    return updates


def verify_dimensions(path: Path, updates: list[DimensionUpdate]) -> None:
    if not updates:
        return
    doc = ezdxf.readfile(path)
    rows = {row.handle: row for row in inspect_dimensions(doc, "").dimensions}
    for update in updates:
        dim = doc.entitydb.get(update.handle)
        row = rows.get(update.handle)
        expected = (
            math.radians(update.after) if update.measurement_unit == "degrees" else update.after
        )
        if (
            not isinstance(dim, Dimension)
            or not row
            or row.relation != "linked"
            or row.associations[0].handle != update.association
            or row.associations[0].endpoints != update.endpoints
            or row.associations[0].flags != update.flags
            or row.associations[0].snaps != update.snaps
            or row.definition_points.keys() != update.definition_points.keys()
            or any(
                Vec3(row.definition_points[key]).distance(value) > 1e-8
                for key, value in update.definition_points.items()
            )
            or [tuple(_point(doc, dim, pick)) for pick in update.endpoints] != update.points
            # Input files may use parameter-only snaps. Our saved output must
            # contain each regenerated coordinate in the native record.
            or [
                tuple(point)
                for code, point in association_tags(doc.entitydb[update.association])
                if code == 10
            ]
            != update.points
            or row.layout != update.layout
            or row.kind != update.kind
            or row.layer != update.layer
            or row.unit_format != update.unit_format
            or row.style != update.style
            or row.text != update.text
            or row.graphics != update.graphics
            or row.scale != update.scale
            or row.precision != update.precision
            or not math.isclose(dimension_angle(dim), update.angle, abs_tol=1e-8, rel_tol=0)
            or not dim.dxf.hasattr("actual_measurement")
            or not math.isclose(dim.dxf.actual_measurement, expected, abs_tol=1e-8, rel_tol=0)
            or not math.isclose(native_measurement(dim), expected, abs_tol=1e-8, rel_tol=0)
            or Vec3(update.anchor).distance(dim.dxf.defpoint) > 1e-8
            or check_graphics(dim)
            or _labels(dim) != update.labels
        ):
            raise DimensionError(f"Dimension {update.handle} failed verification after save.")
