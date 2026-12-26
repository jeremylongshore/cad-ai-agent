"""RevisionApplier — applies approved RevisionOps to a master DXF document."""

from __future__ import annotations

import hashlib
import logging
import math
import uuid
from collections.abc import Callable
from contextlib import ExitStack
from copy import deepcopy
from io import StringIO

import ezdxf
from ezdxf import xref
from ezdxf.document import Drawing
from ezdxf.entities import DXFGraphic, Insert, Layer, Line, LWPolyline, MText, Polyline, Text
from ezdxf.entities.mtext import ColumnType, MTextColumns
from ezdxf.lldxf.const import DXF2000, DXF2004, DXF2018
from ezdxf.math import OCS, Matrix44, Vec3

from ...models.comparison_schema import (
    AppliedRevisionOp,
    ApplyResult,
    ApprovalSet,
    ApprovalStatus,
    RevisionOp,
    RevisionOpType,
)
from ...models.config_schema import RuleConfig
from ...settings import settings
from ..dimension_regeneration import (
    DimensionError,
    affected,
    orphaned_drivers,
    regenerate,
    validate_drivers,
)
from ..dimensions import inspect_dimensions
from .annotations import COLUMN_FIELDS, MTEXT_FIELDS, STYLE_FIELDS, TEXT_FIELDS, style_data
from .appearance import (
    BUILTIN_TYPES,
    ENTITY_DEFAULTS,
    LAYER_DEFAULTS,
    layer_properties,
    linetype_data,
)
from .approval import approval_error
from .block_definitions import remember_import
from .block_references import INSTANCE_FIELDS
from .circular import circular_placement, circular_properties, validate_circular_dimensions
from .ellipse import SHAPE_FIELDS, ellipse_center, ellipse_shape
from .polyline import classic_geometry, native_polyline, update_classic

logger = logging.getLogger(__name__)

# Apply ordering: deterministic for handle safety
_OP_ORDER = {
    RevisionOpType.MODIFY_TEXT: 0,
    RevisionOpType.MODIFY_GEOMETRY: 1,
    RevisionOpType.MODIFY_ATTRIBUTES: 2,
    RevisionOpType.MOVE: 3,
    RevisionOpType.DELETE: 4,
    RevisionOpType.ADD: 5,
}


def _changes_geometry(op: RevisionOp) -> bool:
    # The comparison engine emits a radius-only change as MODIFY_ATTRIBUTES.
    if op.op_type == RevisionOpType.MODIFY_ATTRIBUTES:
        return bool(
            op.forward.keys()
            & {
                "radius",
                "center",
                "start",
                "end",
                "extrusion",
                "start_angle",
                "end_angle",
                "elevation",
                "flags",
            }
        )
    return op.op_type in {RevisionOpType.MOVE, RevisionOpType.MODIFY_GEOMETRY}


def revision_dimensions(doc: Drawing, ops: list[RevisionOp], digest: str):
    """Inspect proposed revision sources, including radius-only changes."""
    return inspect_dimensions(
        doc,
        digest,
        edited={op.target_handle for op in ops if _changes_geometry(op)},
        deleted={op.target_handle for op in ops if op.op_type == RevisionOpType.DELETE},
    )


class RevisionApplier:
    """Applies approved RevisionOps to a master ezdxf document.

    Ordering: MODIFY → MOVE → DELETE → ADD (handle safety).
    """

    def __init__(self, master_doc: ezdxf.document.Drawing) -> None:
        self.imported_blocks: dict[str, str] = {}
        self.doc = master_doc
        self.msp = master_doc.modelspace()

    def apply(
        self,
        ops: list[RevisionOp],
        approval_set: ApprovalSet,
        *,
        fail_fast: bool = False,
    ) -> ApplyResult:
        """Apply approved ops in safe order.

        Skips rejected/pending ops. Records each result.
        """
        run_id = uuid.uuid4().hex[:8]
        applied: list[AppliedRevisionOp] = []
        skipped = 0
        rejected = 0

        statuses = {decision.op_id: decision.status for decision in approval_set.decisions}
        rejected_ids = approval_set.rejected_op_ids

        sorted_ops = sorted(ops, key=lambda o: _OP_ORDER.get(o.op_type, 99))

        approved_ids = approval_set.approved_op_ids - rejected_ids
        selected = [
            op
            for op in sorted_ops
            if op.op_id in approved_ids
            and not approval_error(op, statuses[op.op_id], approval_set.config)
        ]
        geometric_ids = {op.op_id for op in selected if _changes_geometry(op)}
        rows = []
        orphans: set[str] = set()
        if geometric_ids or any(op.op_type == RevisionOpType.DELETE for op in selected):
            report = revision_dimensions(self.doc, selected, "")
            rows = affected(report)
            orphans = orphaned_drivers(self.doc, report)
        drivers = orphans | {h for row in rows for h in row.changed_sources}
        linked_ops = {op.op_id for op in selected if op.target_handle in drivers}
        blocked = None
        originals = {}
        original_paths = {}
        if rows or orphans:
            try:
                validate_drivers(
                    self.doc, rows, RuleConfig(protected_layers=settings.protected_layers), orphans
                )
                for h in drivers:
                    entity = self.doc.entitydb[h]
                    originals[h] = entity.dxf.copy(entity)
                    if isinstance(entity, Polyline):
                        for vertex in entity.vertices:
                            originals[vertex.dxf.handle] = vertex.dxf.copy(vertex)
                    if isinstance(entity, LWPolyline):
                        original_paths[h] = (entity, deepcopy(entity.lwpoints))
            except DimensionError as exc:
                blocked = str(exc)

        for op in sorted_ops:
            if op.op_id in rejected_ids:
                rejected += 1
                continue
            status = statuses.get(op.op_id, ApprovalStatus.PENDING)
            if status in (ApprovalStatus.PENDING, ApprovalStatus.DEFERRED):
                skipped += 1
                continue

            error = approval_error(op, status, approval_set.config)
            if not error and blocked and op.op_id in linked_ops:
                error = blocked
            if error:
                result = AppliedRevisionOp(
                    op_id=op.op_id,
                    op_type=op.op_type,
                    entity_handle=op.target_handle,
                    success=False,
                    error=error,
                )
            else:
                result = self._apply_one(op)
            applied.append(result)

            if fail_fast and not result.success:
                break

        updates = []
        changed = {
            r.entity_handle
            for r in applied
            if r.op_id in linked_ops and r.success and r.op_id in geometric_ids
        }
        if changed:
            try:
                updates = regenerate(
                    self.doc, [r for r in rows if changed.intersection(r.changed_sources)]
                )
            except DimensionError as exc:
                # Partial bundles may retain independent edits. Revert the linked group together.
                for h, attrs in originals.items():
                    self.doc.entitydb[h].dxf = attrs
                for path, vertices in original_paths.values():
                    path.lwpoints = vertices
                for attempt in applied:
                    if attempt.op_id in linked_ops and attempt.success:
                        attempt.success = False
                        attempt.error = str(exc)

        return ApplyResult(
            dimension_updates=updates,
            run_id=run_id,
            applied=applied,
            skipped_count=skipped,
            rejected_count=rejected,
        )

    def _apply_one(self, op: RevisionOp) -> AppliedRevisionOp:
        try:
            handler = {
                RevisionOpType.MOVE: self._apply_move,
                RevisionOpType.DELETE: self._apply_delete,
                RevisionOpType.ADD: self._apply_add,
                RevisionOpType.MODIFY_TEXT: self._apply_modify_text,
                RevisionOpType.MODIFY_GEOMETRY: self._apply_modify_geometry,
                RevisionOpType.MODIFY_ATTRIBUTES: self._apply_modify_attributes,
            }.get(op.op_type)

            if handler is None:
                return AppliedRevisionOp(
                    op_id=op.op_id,
                    op_type=op.op_type,
                    success=False,
                    error=f"Unknown op type: {op.op_type}",
                )
            if op.op_type != RevisionOpType.ADD and op.target_handle:
                target = self._find_entity(op.target_handle)
                if target is not None and target.dxftype() in ("VERTEX", "SEQEND"):
                    raise ValueError("Edit the parent POLYLINE instead of its child record")
            if op.op_type in (
                RevisionOpType.MODIFY_ATTRIBUTES,
                RevisionOpType.MODIFY_GEOMETRY,
                RevisionOpType.MOVE,
            ):
                return self._apply_entity_update(op, handler)
            return handler(op)
        except Exception as exc:
            logger.warning("Failed to apply op %s: %s", op.op_id, exc)
            return AppliedRevisionOp(
                op_id=op.op_id,
                op_type=op.op_type,
                success=False,
                error=str(exc),
            )

    def _apply_entity_update(
        self, op: RevisionOp, handler: Callable[[RevisionOp], AppliedRevisionOp]
    ) -> AppliedRevisionOp:
        entity = self._find_entity(op.target_handle)
        if entity is None:
            return handler(op)

        # One operation can write several native fields before a later setter fails.
        # Retain the state at the start of this operation, including earlier successes.
        with ExitStack() as rollback:
            rollback.callback(setattr, entity, "dxf", entity.dxf.copy(entity))
            if op.op_type == RevisionOpType.MODIFY_GEOMETRY and isinstance(entity, LWPolyline):
                rollback.callback(setattr, entity, "lwpoints", deepcopy(entity.lwpoints))
            if (
                op.op_type == RevisionOpType.MODIFY_ATTRIBUTES
                and isinstance(entity, MText)
                and "text" in op.forward
            ):
                rollback.callback(setattr, entity, "text", entity.text)
            if isinstance(entity, Polyline):
                # Native transforms and appearance setters also update child records.
                for vertex in entity.vertices:
                    rollback.callback(setattr, vertex, "dxf", vertex.dxf.copy(vertex))
            result = handler(op)
            if result.success:
                rollback.pop_all()
            return result

    def _find_entity(self, handle: str):
        return self.doc.entitydb.get(handle)

    def _apply_move(self, op: RevisionOp) -> AppliedRevisionOp:
        entity = self._find_entity(op.target_handle)
        if entity is None:
            return AppliedRevisionOp(
                op_id=op.op_id,
                op_type=op.op_type,
                success=False,
                error=f"Entity {op.target_handle} not found",
            )
        dx = op.forward.get("dx", 0)
        dy = op.forward.get("dy", 0)
        dz = op.forward.get("dz", 0)
        entity.translate(dx, dy, dz)
        return AppliedRevisionOp(
            op_id=op.op_id,
            op_type=op.op_type,
            success=True,
            entity_handle=op.target_handle,
            description=f"Moved by ({dx}, {dy}, {dz})",
        )

    def _apply_delete(self, op: RevisionOp) -> AppliedRevisionOp:
        entity = self._find_entity(op.target_handle)
        if entity is None:
            return AppliedRevisionOp(
                op_id=op.op_id,
                op_type=op.op_type,
                success=False,
                error=f"Entity {op.target_handle} not found",
            )
        self.msp.delete_entity(entity)
        return AppliedRevisionOp(
            op_id=op.op_id,
            op_type=op.op_type,
            success=True,
            entity_handle=op.target_handle,
            description=f"Deleted entity {op.target_handle}",
        )

    def _apply_add(self, op: RevisionOp) -> AppliedRevisionOp:
        snapshot = op.forward.get("snapshot", {})
        appearance = snapshot.get("attributes", {}).get("appearance")
        with ExitStack() as rollback:
            props = None
            if appearance is not None:
                layer = snapshot.get("layer", op.target_layer)
                props = _prepare_appearance(self.doc, layer, appearance, rollback)
            result = self._add_entity(op)
            if result.success:
                if props is not None:
                    assert result.entity_handle is not None
                    entity = self._find_entity(result.entity_handle)
                    rollback.callback(self.msp.delete_entity, entity)
                    _set_appearance(entity, props)
                rollback.pop_all()
            return result

    def _add_entity(self, op: RevisionOp) -> AppliedRevisionOp:
        snapshot = op.forward.get("snapshot", {})
        entity_type = snapshot.get("entity_type", "")
        layer = snapshot.get("layer", op.target_layer)
        points = snapshot.get("points", [])

        polyline = None
        if entity_type == "LWPOLYLINE" and points:
            polyline = native_polyline(points, snapshot.get("attributes", {}))

        annotation = None
        record = snapshot.get("attributes", {}).get("annotation")
        if entity_type in ("TEXT", "MTEXT") and record is not None:
            annotation = _restore_annotation(self.doc, entity_type, record, layer)

        if entity_type == "INSERT":
            block = _add_block_reference(self.doc, snapshot, layer, self.imported_blocks)
            return AppliedRevisionOp(
                op_id=op.op_id,
                op_type=op.op_type,
                success=True,
                entity_handle=block.dxf.handle,
                description=f"Added INSERT on {layer}",
            )

        curve = None
        if entity_type == "ELLIPSE" and len(points) == 1:
            if self.doc.dxfversion < DXF2000:
                raise ValueError("Native ELLIPSE delivery requires a DXF R2000 or newer master.")
            curve = {"center": ellipse_center(points[0]), **ellipse_shape(snapshot["attributes"])}
        if entity_type in ("ARC", "CIRCLE") and len(points) == 1:
            point = points[0]
            curve = circular_properties(
                entity_type, (point["x"], point["y"], point.get("z") or 0.0), snapshot["attributes"]
            )

        # Ensure layer exists
        if layer not in self.doc.layers:
            self.doc.layers.add(layer)

        new_entity: ezdxf.entities.DXFGraphic | None = None

        if entity_type == "LINE" and len(points) >= 2:
            start = (points[0]["x"], points[0]["y"], points[0].get("z") or 0.0)
            end = (points[1]["x"], points[1]["y"], points[1].get("z") or 0.0)
            new_entity = self.msp.add_line(start, end, dxfattribs={"layer": layer})
        elif curve is not None:
            new_entity = self.msp.new_entity(entity_type, {"layer": layer, **curve})
        elif polyline is not None:
            pts, attrs, closed = polyline
            new_entity = self.msp.add_lwpolyline(
                pts, format="xyseb", close=closed, dxfattribs={"layer": layer, **attrs}
            )
        elif entity_type == "POLYLINE" and snapshot.get("attributes", {}).get("classic_2d"):
            pts, attrs, closed = classic_geometry(points, snapshot["attributes"])
            new_entity = self.msp.add_polyline2d(
                pts, format="xyseb", close=closed, dxfattribs={"layer": layer, **attrs}
            )
        elif annotation is not None:
            self.msp.add_entity(annotation)
            new_entity = annotation
        elif entity_type == "TEXT":
            text = snapshot.get("text_content", "")
            insert = (points[0]["x"], points[0]["y"], points[0].get("z") or 0) if points else (0, 0)
            new_entity = self.msp.add_text(text, dxfattribs={"layer": layer, "insert": insert})
        elif entity_type == "MTEXT":
            text = snapshot.get("text_content", "")
            insert = (points[0]["x"], points[0]["y"], points[0].get("z") or 0) if points else (0, 0)
            new_entity = self.msp.add_mtext(text, dxfattribs={"layer": layer, "insert": insert})
        else:
            return AppliedRevisionOp(
                op_id=op.op_id,
                op_type=op.op_type,
                success=False,
                error=f"Unsupported entity type for add: {entity_type}",
            )

        return AppliedRevisionOp(
            op_id=op.op_id,
            op_type=op.op_type,
            success=True,
            entity_handle=new_entity.dxf.handle,
            description=f"Added {entity_type} on {layer}",
        )

    def _apply_modify_text(self, op: RevisionOp) -> AppliedRevisionOp:
        entity = self._find_entity(op.target_handle)
        if entity is None:
            return AppliedRevisionOp(
                op_id=op.op_id,
                op_type=op.op_type,
                success=False,
                error=f"Entity {op.target_handle} not found",
            )

        new_text = op.forward.get("new_text", "")
        dxf_type = entity.dxftype()

        if dxf_type == "TEXT":
            entity.dxf.text = new_text
        elif isinstance(entity, MText):
            if "mtext_columns" in op.forward:
                columns = [entity, *(entity.columns.linked_columns if entity.columns else [])]
                content = op.forward["mtext_columns"]
                layout = entity.columns
                if "mtext_layout" in op.forward and op.forward["mtext_layout"] != [
                    int(layout.column_type) if layout else None,
                    layout.count if layout else None,
                ]:
                    raise ValueError(
                        "Cannot apply MTEXT content across incompatible column layouts."
                    )
                if len(columns) != len(content) or not all(isinstance(c, str) for c in content):
                    raise ValueError(
                        "Cannot apply MTEXT wording across incompatible column layouts."
                    )
                for column, value in zip(columns, content, strict=True):
                    column.text = value
            else:
                entity.text = new_text
        else:
            return AppliedRevisionOp(
                op_id=op.op_id,
                op_type=op.op_type,
                success=False,
                error=f"Cannot modify text on {dxf_type}",
            )

        return AppliedRevisionOp(
            op_id=op.op_id,
            op_type=op.op_type,
            success=True,
            entity_handle=op.target_handle,
            description=op.description or f"Text changed to {new_text!r}",
        )

    def _apply_modify_geometry(self, op: RevisionOp) -> AppliedRevisionOp:
        entity = self._find_entity(op.target_handle)
        if entity is None:
            return AppliedRevisionOp(
                op_id=op.op_id,
                op_type=op.op_type,
                success=False,
                error=f"Entity {op.target_handle} not found",
            )

        new_points = op.forward.get("new_points", [])
        dxf_type = entity.dxftype()

        if dxf_type == "LINE" and len(new_points) >= 2:
            entity.dxf.start = (
                new_points[0]["x"],
                new_points[0]["y"],
                new_points[0].get("z", 0),
            )
            entity.dxf.end = (
                new_points[1]["x"],
                new_points[1]["y"],
                new_points[1].get("z", 0),
            )
        elif dxf_type == "ELLIPSE" and len(new_points) == 1:
            entity.dxf.center = ellipse_center(new_points[0])
        elif dxf_type in ("CIRCLE", "ARC") and len(new_points) == 1:
            point = new_points[0]
            center = (point["x"], point["y"], point.get("z") or 0.0)
            if dxf_type == "ARC" and "extrusion" not in op.forward:
                # Legacy ARC snapshots stored the center in native OCS.
                entity.dxf.center = center
            else:
                normal = op.forward.get("extrusion", entity.dxf.extrusion)
                entity.update_dxf_attribs(circular_placement(center, normal))
            if dxf_type == "ARC" and "start_angle" in op.forward:
                validate_circular_dimensions(op.forward)
                entity.dxf.start_angle = op.forward["start_angle"]
                entity.dxf.end_angle = op.forward["end_angle"]
        elif isinstance(entity, Polyline):
            update_classic(entity, new_points, op.forward.get("polyline", {}))
        elif dxf_type == "LWPOLYLINE":
            pts, attrs, closed = native_polyline(new_points, op.forward.get("polyline", {}), entity)
            entity.set_points(pts, format="xyseb")
            entity.closed = closed
            for key, value in attrs.items():
                setattr(entity.dxf, key, value)
        else:
            return AppliedRevisionOp(
                op_id=op.op_id,
                op_type=op.op_type,
                success=False,
                error=f"Cannot modify geometry on {dxf_type}",
            )

        return AppliedRevisionOp(
            op_id=op.op_id,
            op_type=op.op_type,
            success=True,
            entity_handle=op.target_handle,
            description=f"Geometry modified on {dxf_type}",
        )

    def _apply_modify_attributes(self, op: RevisionOp) -> AppliedRevisionOp:
        entity = self._find_entity(op.target_handle)
        if entity is None:
            return AppliedRevisionOp(
                op_id=op.op_id,
                op_type=op.op_type,
                success=False,
                error=f"Entity {op.target_handle} not found",
            )

        if "annotation_width" in op.forward:
            if (
                op.forward.keys() != {"annotation_width"}
                or entity.dxftype() not in ("TEXT", "MTEXT")
                or not isinstance(entity, (Text, MText))
            ):
                raise ValueError("Width approval requires a separate TEXT or MTEXT edit.")
            _apply_annotation_width(entity, op.forward["annotation_width"])
            return AppliedRevisionOp(
                op_id=op.op_id,
                op_type=op.op_type,
                entity_handle=op.target_handle,
                description=op.description,
                success=True,
            )

        if "appearance" in op.forward:
            if op.forward.keys() != {"appearance"}:
                raise ValueError("Appearance requires a separate review operation.")
            with ExitStack() as rollback:
                props = _prepare_appearance(
                    self.doc, entity.dxf.layer, op.forward["appearance"], rollback
                )
                _set_appearance(entity, props)
                rollback.pop_all()
            return AppliedRevisionOp(
                op_id=op.op_id,
                op_type=op.op_type,
                entity_handle=op.target_handle,
                description=op.description,
                success=True,
            )

        height_field = {"TEXT": "height", "MTEXT": "char_height"}.get(entity.dxftype())
        if height_field and height_field in op.forward:
            height = op.forward[height_field]
            if (
                isinstance(height, bool)
                or not isinstance(height, (float, int))
                or not math.isfinite(height)
                or height <= 0
            ):
                raise ValueError("Annotation base height must be a finite positive number.")

        if entity.dxftype() in ("ARC", "CIRCLE"):
            validate_circular_dimensions(op.forward)
        if entity.dxftype() == "ELLIPSE" and any(key in op.forward for key in SHAPE_FIELDS):
            current = {key: getattr(entity.dxf, key) for key in SHAPE_FIELDS}
            ellipse_shape({**current, **op.forward})
        definition = op.forward.get("block_definition")
        for key, value in op.forward.items():
            if key == "block_definition":
                continue
            try:
                if key == "rotation" and isinstance(entity, MText):
                    links = entity.columns.linked_columns if entity.columns else []
                    if links:
                        old_frame = entity.ucs()
                        offsets = [old_frame.from_wcs(link.dxf.insert) for link in links]
                    entity.set_rotation(value)
                    if links:
                        new_frame = entity.ucs()
                        for link, offset in zip(links, offsets, strict=True):
                            link.dxf.insert = new_frame.to_wcs(offset)
                else:
                    setattr(entity.dxf, key, value)
            except Exception as exc:
                return AppliedRevisionOp(
                    op_id=op.op_id,
                    op_type=op.op_type,
                    success=False,
                    error=f"Failed to set {key}={value}: {exc}",
                )

        if definition is not None:
            if not isinstance(entity, Insert):
                raise ValueError("A block definition requires an INSERT target")
            entity.dxf.name = _resolve_definition(self.doc, definition, self.imported_blocks)

        return AppliedRevisionOp(
            op_id=op.op_id,
            op_type=op.op_type,
            success=True,
            entity_handle=op.target_handle,
            description=f"Attributes modified: {list(op.forward.keys())}",
        )


def _apply_annotation_width(entity: Text | MText, width: dict) -> None:
    """Validate the entire edit before updating any native field."""
    if isinstance(entity, MText):
        columns = entity.columns
        layout = (
            [
                int(columns.column_type),
                columns.count,
                columns.auto_height,
                columns.reversed_column_flow,
            ]
            if columns
            else None
        )
        if width.get("layout") != layout:
            raise ValueError("Cannot apply MTEXT widths across incompatible column layouts.")
        fields = {"wrap_width"}
        if columns:
            fields.update(("column_width", "total_width", "gutter_width"))
    else:
        columns = None
        fields = {"width_factor"}
    if width.keys() - {"layout", "offsets"} != fields:
        raise ValueError("Width approval does not match the native annotation fields.")
    for key in fields:
        number = width[key]
        if (
            isinstance(number, bool)
            or not isinstance(number, (int, float))
            or not math.isfinite(number)
            or number < 0
            or (key in ("width_factor", "column_width") and number == 0)
        ):
            raise ValueError(f"Invalid native annotation width for {key}: {number!r}.")
    if isinstance(entity, MText) and columns:
        links = columns.linked_columns
        offsets = width.get("offsets", [])
        if len(links) != len(offsets) or not all(
            len(v) == 3 and all(math.isfinite(n) for n in v) for v in offsets
        ):
            raise ValueError("Cannot apply MTEXT widths to inconsistent linked column positions.")
        ucs = entity.ucs()
        placements = [ucs.to_wcs(Vec3(v)) for v in offsets]
        columns.width, columns.gutter_width, columns.total_width = (
            width["column_width"],
            width["gutter_width"],
            width["total_width"],
        )
        # ezdxf exposes a shallow copy and setup_columns() only accepts new notes.
        # Install the validated configuration with the original linked entity identities.
        entity._columns = columns
        for link, insert in zip(links, placements, strict=True):
            link.dxf.insert = insert
    entity.dxf.width = width["wrap_width"] if isinstance(entity, MText) else width["width_factor"]


def _check_fields(kind, props: dict, version: str) -> None:
    if not props:
        return
    if "ltscale" in props and not math.isfinite(props["ltscale"]):
        raise ValueError("Linetype scale must be finite.")
    for key in props:
        definition = kind.DXFATTRIBS.get(key)
        if definition is None or definition.dxfversion > version:
            raise ValueError(f"{kind.DXFTYPE} property {key} requires a newer master DXF version.")
    native = kind.new(dxfattribs=props)
    if any(getattr(native.dxf, key) != value for key, value in props.items()):
        raise ValueError(f"Invalid {kind.DXFTYPE} appearance would be changed by the DXF writer.")


def _prepare_appearance(doc: Drawing, layer_name: str, record: dict, rollback: ExitStack) -> dict:
    """Resolve resources without replacing any definition already used by the master."""
    props = dict(record.get("fields", {}))
    layer = dict(record.get("layer", {}))
    types = record.get("linetypes", {})
    if props.keys() - ENTITY_DEFAULTS.keys():
        raise ValueError("Unknown entity appearance property.")
    if layer.pop("viewport_overrides", False):
        raise ValueError(f"Cannot replay viewport-specific properties of layer {layer_name}.")
    if layer_name in doc.layers and layer_properties(doc, layer_name) != layer:
        raise ValueError(f"Layer {layer_name} has different properties in the master.")
    line_type = props.get("linetype", "BYLAYER")
    layer_type = layer.get("linetype", "CONTINUOUS")
    if types.keys() != {line_type, layer_type} - BUILTIN_TYPES:
        raise ValueError("Incomplete linetype definitions for reviewed appearance.")
    effective = layer_type if line_type == "BYLAYER" else line_type
    if effective in types:
        scale = props.get("ltscale", 1.0) / doc.header["$LTSCALE"]
        if scale != 1:
            props["ltscale"] = scale
        else:
            props.pop("ltscale", None)
    _check_fields(Line, props, doc.dxfversion)
    transparency = layer.pop("transparency", None)
    if layer.keys() - LAYER_DEFAULTS.keys():
        raise ValueError("Unknown layer appearance property.")
    _check_fields(Layer, layer, doc.dxfversion)
    if transparency is not None and doc.dxfversion < DXF2004:
        raise ValueError("Layer transparency requires a DXF R2004 or newer master.")

    for name, data in types.items():
        if "error" in data:
            raise ValueError(data["error"])
        if name in doc.linetypes:
            if linetype_data(doc, name, 1.0) != data:
                raise ValueError(f"Linetype {name} has a different pattern in the master.")
        else:
            values = data.get("pattern")
            if not values or not all(math.isfinite(v) for v in values):
                raise ValueError(f"Missing or unsupported linetype definition for {name}.")
            doc.linetypes.new(name, dxfattribs={"pattern": values})
            rollback.callback(doc.linetypes.remove, name)
    if layer_name not in doc.layers:
        new = doc.layers.new(layer_name, dxfattribs=layer)
        rollback.callback(doc.layers.remove, layer_name)
        if transparency is not None:
            if "AcCmTransparency" not in doc.appids:
                doc.appids.new("AcCmTransparency")
                rollback.callback(doc.appids.remove, "AcCmTransparency")
            new.set_xdata("AcCmTransparency", [(1071, transparency)])
    return props


def _set_appearance(entity: DXFGraphic, props: dict) -> None:
    # ezdxf propagates a POLYLINE linetype setter to every vertex, including vertices
    # with independent overrides. Replay only the parent and its matching child tags.
    if isinstance(entity, Polyline) and entity.dxf.linetype.upper() != props.get(
        "linetype", "BYLAYER"
    ):
        inherited = entity.dxf.linetype.upper()
        if "linetype" in props:
            independent = [
                (v, v.dxf.get("linetype"))
                for v in entity.vertices
                if v.dxf.linetype.upper() != inherited
            ]
            entity.dxf.linetype = props["linetype"]
            for vertex, value in independent:
                if value is None:
                    vertex.dxf.discard("linetype")
                else:
                    vertex.dxf.linetype = value
        else:
            for vertex in entity.vertices:
                if vertex.dxf.linetype.upper() == inherited:
                    vertex.dxf.discard("linetype")
    for key in ENTITY_DEFAULTS:
        if key in props:
            if getattr(entity.dxf, key) != props[key]:
                setattr(entity.dxf, key, props[key])
        elif entity.dxf.hasattr(key):
            # With no true_color tag, CAD displays the inherited or indexed color again.
            entity.dxf.discard(key)


def _install_style(doc: Drawing, name: str, data: dict, rollback: ExitStack | None) -> str:
    candidate = name
    index = 1
    while candidate in doc.styles:
        if style_data(doc.styles.get(candidate)) == data:
            return candidate
        candidate = f"{name}_revision_{index}"
        index += 1
    family, italic, bold = data["extended_font"]
    style = doc.styles.new(candidate, dxfattribs={k: data["properties"][k] for k in STYLE_FIELDS})
    if rollback is not None:
        rollback.callback(doc.styles.remove, candidate)
    if family or italic or bold:
        style.set_extended_font_data(family, italic=italic, bold=bold)
    return candidate


def _restore_columns(entity: MText, data: dict, version: str) -> None:
    columns = MTextColumns()
    columns.column_type = ColumnType(data["column_type"])
    for key in COLUMN_FIELDS:
        setattr(columns, key, data[key])
    linked = data["linked"]
    if version < DXF2018:
        if len(linked) + 1 != columns.count:
            raise ValueError("This column layout requires a DXF R2018 or newer master drawing")
        for link in linked:
            child = MText.new(dxfattribs={**entity.dxfattribs(), "insert": link["insert"]})
            child.text = link["content"]
            columns.linked_columns.append(child)
    else:
        entity.text += "".join(link["content"] for link in linked)
    entity.setup_columns(columns)


def _restore_annotation(
    doc: Drawing, kind: str, record: dict, layer: str, rollback: ExitStack | None = None
) -> Text | MText:
    """Build and transform an unbound label before installing its target text style."""
    if kind == "MTEXT" and doc.dxfversion < DXF2000:
        raise ValueError("MTEXT requires a DXF R2000 or newer master drawing")
    fields = MTEXT_FIELDS if kind == "MTEXT" else TEXT_FIELDS
    props = {key: value for key, value in record["dxf"].items() if key in fields}
    entity: MText | Text
    if kind == "MTEXT":
        entity = MText.new(dxfattribs={**props, "layer": layer})
        entity.text = record["content"]
        if "columns" in record:
            _restore_columns(entity, record["columns"], doc.dxfversion)
    else:
        entity = Text.new(dxfattribs={**props, "layer": layer, "text": record["content"]})
    for key in props:
        definition = entity.DXFATTRIBS.get(key)
        if definition is not None and definition.dxfversion > doc.dxfversion:
            raise ValueError(f"{kind} property {key} requires a newer master DXF version")

    style = record.get("style")
    if "matrix" in record:
        matrix = Matrix44(record["matrix"])
        entity.transform(matrix)
        scale = matrix.transform_direction((0, 0, 1)).magnitude
        if isinstance(entity, MText) and entity.dxf.hasattr("defined_height"):
            entity.dxf.defined_height *= scale
        if style and style["properties"]["height"]:
            height = style["properties"]["height"] * scale
            style = {**style, "properties": {**style["properties"], "height": height}}
    if style:
        entity.dxf.style = _install_style(doc, entity.dxf.style, style, rollback)
    return entity


def _import_definition(doc: Drawing, name: str, data: str, source_name: str) -> str:
    source = ezdxf.read(StringIO(data))
    markers = list(source.modelspace())
    if len(markers) != 1 or not isinstance(markers[0], Insert) or markers[0].dxf.name != name:
        raise ValueError(f"Invalid portable block definition for {name}")
    if name not in source.blocks or source.dxfversion > doc.dxfversion:
        raise ValueError(f"Block {name} is missing or incompatible with the master DXF version")
    model = doc.modelspace()
    start = len(model)
    loader = xref.Loader(source, doc, conflict_policy=xref.ConflictPolicy.NUM_PREFIX)
    loader.load_modelspace()
    loader.execute()
    marker = model[start]
    try:
        if not isinstance(marker, Insert) or marker.dxf.name not in doc.blocks:
            raise ValueError(f"Could not import revision definition for {name}")
        remember_import(source, name, source_name, doc, marker.dxf.name)
        return str(marker.dxf.name)
    finally:
        model.delete_entity(marker)


def _resolve_definition(doc: Drawing, definition: dict, imported: dict[str, str]) -> str:
    if "error" in definition:
        raise ValueError(definition["error"])
    drawing = definition["drawing"]
    key = hashlib.sha256(drawing.encode()).hexdigest()
    if key not in imported:
        imported[key] = _import_definition(
            doc, definition["root"], drawing, definition.get("source_name", definition["root"])
        )
    return imported[key]


def _add_block_reference(
    doc: Drawing, snapshot: dict, layer: str, imported: dict[str, str]
) -> Insert:
    name = snapshot.get("block_name")
    attrs = snapshot.get("attributes", {})
    definition = attrs.get("block_definition", {})
    if "error" in definition:
        raise ValueError(definition["error"])
    if not name or (not definition and name not in doc.blocks):
        raise ValueError(f"Block definition not found: {name}")
    points = snapshot.get("points", [])
    point = points[0] if points else {}
    position = (point.get("x", 0), point.get("y", 0), point.get("z") or 0)
    normal = attrs.get("extrusion", (0, 0, 1))
    props = {key: attrs[key] for key in INSTANCE_FIELDS if key in attrs}
    # Older operation producers used the unprefixed names for instance transforms.
    for key in ("xscale", "yscale", "zscale", "rotation"):
        props[key] = attrs.get(f"insert_{key}", attrs.get(key, 0 if key == "rotation" else 1))
    block = Insert.new(
        dxfattribs={
            **props,
            "name": name,
            "layer": layer,
            "extrusion": normal,
            "insert": OCS(normal).from_wcs(position),
        }
    )
    with ExitStack() as rollback:
        layers = {layer}
        for label in attrs.get("block_labels", []):
            kind, tag_layer = label["kind"], label["layer"]
            if kind == "MTEXT" and doc.dxfversion < DXF2018:
                raise ValueError("Multiline block attributes require a DXF R2018 or newer master")
            text = _restore_annotation(doc, kind, label["annotation"], tag_layer, rollback)
            attr_props = {
                k: v
                for k, v in label["properties"].items()
                if k in {"flags", "field_length", "lock_position"}
            }
            if isinstance(text, MText):
                attrib = block.add_attrib(
                    label["tag"], "", dxfattribs={**attr_props, "layer": tag_layer}
                )
                attrib.set_mtext(text)
            else:
                attr_props.update(text.dxfattribs(drop={"handle", "owner", "text", "insert"}))
                block.add_attrib(label["tag"], text.dxf.text, text.dxf.insert, attr_props)
            layers.add(tag_layer)
        for layer_name in layers:
            if layer_name not in doc.layers:
                doc.layers.add(layer_name)
                rollback.callback(doc.layers.remove, layer_name)
        if definition:
            scale = definition["scale"]
            if not math.isfinite(scale) or scale <= 0:
                raise ValueError(f"Invalid unit scale for revision block {name}")
            for axis in ("xscale", "yscale", "zscale"):
                setattr(block.dxf, axis, getattr(block.dxf, axis) * scale)
            block.dxf.name = _resolve_definition(doc, definition, imported)
        doc.modelspace().add_entity(block)
        rollback.callback(doc.modelspace().delete_entity, block)
        if "block_labels" not in attrs and attrs.get("attribs"):
            # Legacy snapshots carry only values. Recover placement from the master's ATTDEFs.
            block.add_auto_attribs(attrs["attribs"])
            for default in list(block.attribs):
                if default.dxf.tag not in attrs["attribs"]:
                    block.delete_attrib(default.dxf.tag)
            for tag, value in attrs["attribs"].items():
                if not block.has_attrib(tag):
                    block.add_attrib(tag, value, block.dxf.insert, {"extrusion": normal})
        rollback.pop_all()
    return block
