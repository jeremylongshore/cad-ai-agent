"""Edit preview builder — generates before/after previews from EditPlans.

Looks up entity state from the DrawingContext via EntityIndex and builds
a typed EditPreview with per-action before/after diffs.
"""

from __future__ import annotations

import time
from pathlib import Path

from ezdxf.document import Drawing
from ezdxf.entities import Arc, DXFGraphic
from ezdxf.lldxf.const import DXFError
from ezdxf.math import Vec3
from pydantic import ValidationError

from ..models.cad_schema import DrawingContext, EntityRef
from ..models.config_schema import RuleConfig
from ..models.plan_schema import EditAction, EditActionType, EditPlan
from ..models.preview_schema import ActionPreview, EditPreview, PreviewStatus
from ..models.response_schema import RiskLevel
from ..otel import get_tracer
from .dimension_regeneration import (
    DimensionError,
    affected,
    edit_dependencies,
    orphaned_drivers,
    regenerate,
    validate_drivers,
)
from .dxf_reader import read_entity_ref
from .edit_engine import EditEngine
from .plan_converter import drawing_digest, plan_to_changeset

tracer = get_tracer(__name__)


class EditPreviewBuilder:
    """Builds EditPreview objects from EditPlan + DrawingContext."""

    def __init__(self, context: DrawingContext, rules: RuleConfig | None = None) -> None:
        self._rules = rules or RuleConfig()
        self._context = context

    def build(self, plan: EditPlan, *, source_path: Path | None = None) -> EditPreview:
        """Rehearse on a private native drawing when supplied, or summarize an in-memory plan."""
        start = time.monotonic()

        preview = EditPreview(
            plan_id=plan.plan_id,
            selected_entity_handles=plan.selected_entity_handles,
            request_id=plan.request_id,
            requires_approval=plan.requires_approval,
            approval_requirements=[r.description for r in plan.approval_requirements],
        )

        # Early return for blocked/unclear plans
        if plan.is_blocked:
            preview.status = PreviewStatus.BLOCKED
            preview.summary = "Plan is blocked: " + "; ".join(plan.blocked_reasons)
            preview.warnings = list(plan.blocked_reasons)
            preview.preview_build_ms = (time.monotonic() - start) * 1000
            return preview

        if plan.needs_clarification:
            preview.status = PreviewStatus.NEEDS_CLARIFICATION
            preview.summary = plan.rationale or "Plan needs clarification."
            preview.warnings = list(plan.blocked_reasons)
            preview.preview_build_ms = (time.monotonic() - start) * 1000
            return preview

        if source_path is None:
            action_previews = [
                self._build_action_preview(
                    action,
                    self._context.index.get_by_handle(action.target_handle)
                    if action.target_handle
                    else None,
                )
                for action in plan.actions
            ]
        else:
            try:
                if plan.source_sha256 and drawing_digest(source_path) != plan.source_sha256:
                    preview.status = PreviewStatus.BLOCKED
                    preview.summary = "The source drawing has changed. Request a new plan."
                    preview.warnings = [preview.summary]
                    preview.preview_build_ms = (time.monotonic() - start) * 1000
                    return preview
                with tracer.start_as_current_span("cad.rehearse_edit_preview") as span:
                    span.set_attribute("cad.ops.count", len(plan.actions))
                    action_previews = self._rehearse(plan, source_path, preview)
            except ValidationError:
                preview.status = PreviewStatus.BLOCKED
                preview.summary = "Cannot verify the native edit data. Check the source DXF."
                preview.warnings = [preview.summary]
                preview.preview_build_ms = (time.monotonic() - start) * 1000
                return preview
            except (OSError, DXFError):
                preview.status = PreviewStatus.BLOCKED
                preview.summary = (
                    "Cannot read the current DXF. Reopen the drawing and request a new plan."
                )
                preview.warnings = [preview.summary]
                preview.preview_build_ms = (time.monotonic() - start) * 1000
                return preview

        preview.actions = action_previews
        preview.total_actions = len(action_previews)
        preview.destructive_count = sum(1 for a in action_previews if a.is_destructive)
        preview.blocked_count = sum(1 for a in action_previews if a.validation_status == "blocked")

        # Aggregates
        if action_previews:
            preview.confidence = min(a.confidence for a in action_previews)
            risk_order = {
                RiskLevel.NONE: 0,
                RiskLevel.LOW: 1,
                RiskLevel.MEDIUM: 2,
                RiskLevel.HIGH: 3,
            }
            preview.risk_level = max(
                (a.risk_level for a in action_previews),
                key=lambda r: risk_order.get(r, 0),
            )

        # Collect warnings
        all_warnings: list[str] = []
        for ap in action_previews:
            all_warnings.extend(ap.warnings)
        if preview.dimension_report and (
            preview.dimension_report.unassigned_associations
            or any(row.review for row in preview.dimension_report.dimensions)
        ):
            all_warnings.append(
                "Review affected dimensions and unresolved annotations before issue."
            )
        preview.warnings = all_warnings

        # Summary
        preview.summary = self._build_summary(action_previews)
        if preview.blocked_count:
            preview.status = PreviewStatus.BLOCKED
            preview.summary = "; ".join(
                f"Action {index} ({ap.action_type}): {reason}"
                for index, ap in enumerate(action_previews, 1)
                for reason in ap.blockers
            )

        preview.preview_build_ms = (time.monotonic() - start) * 1000
        return preview

    def _rehearse(
        self, plan: EditPlan, source_path: Path, report: EditPreview
    ) -> list[ActionPreview]:
        engine = EditEngine(source_path)
        changeset, action_indices = plan_to_changeset(plan, self._context)
        dimensions = edit_dependencies(
            engine.doc, changeset, plan.source_sha256 or drawing_digest(source_path)
        )
        orphans = orphaned_drivers(engine.doc, dimensions)
        if dimensions.dimensions or dimensions.unassigned_associations:
            report.dimension_report = dimensions
        previews = []
        by_action = {action_indices[i]: op for i, op in enumerate(changeset.operations)}
        for index, action in enumerate(plan.actions):
            entity = read_entity_ref(engine.doc, action.target_handle)
            preview = self._build_action_preview(action, entity)
            # Capture native coordinates before apply_operation mutates the entity in place.
            before = self._entity_state(entity, engine.doc)
            if "position" in preview.before_state and "position" in before:
                preview.before_state["position"] = before["position"]
            previews.append(preview)
            if index not in by_action:
                break
            result = engine._execute_geometry(by_action[index])
            if not result.success:
                preview.after_state = {}
                preview.validation_status = "blocked"
                preview.blockers.append(result.description)
                break
            target = read_entity_ref(engine.doc, result.entity_handle)
            after = self._entity_state(target, engine.doc)
            if action.action_type == EditActionType.MOVE_ENTITY:
                preview.after_state.pop("position", None)
                if "position" in after:
                    preview.after_state["position"] = after["position"]
            elif action.action_type == EditActionType.EDIT_TEXT and target:
                preview.after_state["text"] = target.text_content
            elif action.action_type != EditActionType.DELETE_ENTITY:
                preview.before_state.update(before)
                preview.after_state.update(after)
        rows = affected(dimensions)
        if (rows or orphans) and previews and not any(p.blockers for p in previews):
            try:
                validate_drivers(engine.doc, rows, self._rules, orphans)
                report.dimension_updates = regenerate(engine.doc, rows)
            except DimensionError as exc:
                drivers = orphans | {h for row in rows for h in row.changed_sources}
                item = next((p for p in previews if p.target_handle in drivers), previews[-1])
                item.validation_status = "blocked"
                item.blockers.append(str(exc))
        return previews

    @staticmethod
    def _coordinates(point: Vec3) -> dict[str, float]:
        coordinates = {"x": point.x, "y": point.y}
        if point.z:
            coordinates["z"] = point.z
        return coordinates

    @classmethod
    def _entity_state(cls, entity: EntityRef | None, doc: Drawing) -> dict:
        if not entity:
            return {}
        native = doc.entitydb[entity.handle]
        assert isinstance(native, DXFGraphic)
        state: dict = {
            "entity_type": entity.entity_type.value,
            "layer": entity.layer,
            "space": entity.space,
        }
        position = entity.world_insert_point
        if position is not None:
            state["position"] = cls._coordinates(Vec3(position.x, position.y, position.z or 0))
        if isinstance(native, Arc):
            state["start"] = cls._coordinates(native.start_point)
            state["end"] = cls._coordinates(native.end_point)
            state["angle_space"] = "OCS"
            state["normal"] = dict(zip(("x", "y", "z"), native.ocs().uz, strict=True))
        if entity.text_content is not None:
            state["text"] = entity.text_content
        if entity.geometry:
            geometry = entity.geometry
            for key in ("radius", "start_angle", "end_angle"):
                value = getattr(geometry, key)
                if value is not None:
                    state[key] = value
            if geometry.kind == "line" and geometry.points:
                state["end"] = geometry.points[-1].model_dump(exclude_none=True)
        return state

    def _build_action_preview(self, action: EditAction, entity: EntityRef | None) -> ActionPreview:
        """Build preview for one action using its state immediately before execution."""
        before: dict = {}
        after: dict = {}
        is_destructive = False
        warnings: list[str] = []

        if action.action_type == EditActionType.MOVE_ENTITY:
            before, after = self._preview_move(action, entity)
        elif action.action_type == EditActionType.EDIT_TEXT:
            before, after = self._preview_edit_text(action, entity)
        elif action.action_type == EditActionType.DELETE_ENTITY:
            before, after, is_destructive = self._preview_delete(action, entity)
        elif action.action_type == EditActionType.ADD_BLOCK:
            before, after = self._preview_add_block(action)
        elif action.action_type == EditActionType.REPLICATE_NOTE:
            before, after = self._preview_replicate(action)

        if action.target_handle and entity is None:
            warnings.append(f"Entity {action.target_handle} not found in drawing")

        # Forward action-level warnings
        warnings.extend(action.validation.warnings)

        return ActionPreview(
            action_id=action.action_id,
            action_type=action.action_type.value,
            description=action.rationale,
            target_handle=action.target_handle,
            target_space=action.target_space,
            params=action.params,
            target_layer=action.target_layer or (entity.layer if entity else None),
            target_entity_type=action.target_entity_type
            or (entity.entity_type.value if entity else None),
            before_state=before,
            after_state=after,
            confidence=action.confidence,
            risk_level=action.risk_level,
            is_destructive=is_destructive,
            warnings=warnings,
            ambiguity=list(action.ambiguity),
            validation_status=action.validation.status.value,
            blockers=list(action.validation.blockers),
        )

    def _preview_move(self, action: EditAction, entity) -> tuple[dict, dict]:
        dx = action.params.get("dx", 0)
        dy = action.params.get("dy", 0)
        before: dict = {}
        after: dict = {}

        if entity and entity.insert_point:
            before = {"position": {"x": entity.insert_point.x, "y": entity.insert_point.y}}
            after = {
                "position": {
                    "x": entity.insert_point.x + dx,
                    "y": entity.insert_point.y + dy,
                },
                "delta": {"dx": dx, "dy": dy},
            }
        else:
            before = {"position": None}
            after = {"delta": {"dx": dx, "dy": dy}}

        return before, after

    def _preview_edit_text(self, action: EditAction, entity) -> tuple[dict, dict]:
        new_text = action.params.get("new_text", "")
        old_text = entity.text_content if entity else None
        before = {"text": old_text}
        after = {"text": new_text}
        return before, after

    def _preview_delete(self, action: EditAction, entity) -> tuple[dict, dict, bool]:
        before: dict = {}
        if entity:
            before = {
                "entity_type": entity.entity_type.value,
                "layer": entity.layer,
            }
            if entity.insert_point:
                before["position"] = {
                    "x": entity.insert_point.x,
                    "y": entity.insert_point.y,
                }
            if entity.text_content:
                before["text"] = entity.text_content
        return before, {}, True

    def _preview_add_block(self, action: EditAction) -> tuple[dict, dict]:
        block_name = action.params.get("block_name", "")
        insert_point = action.params.get("insert_point", {})
        after = {"block_name": block_name, "insert_point": insert_point}
        return {}, after

    def _preview_replicate(self, action: EditAction) -> tuple[dict, dict]:
        source_handles = action.params.get("source_handles", [])
        target_centroid = action.params.get("target_centroid", {})
        before = {"source_handles": source_handles}
        after = {"target_centroid": target_centroid}
        return before, after

    @staticmethod
    def _build_summary(previews: list[ActionPreview]) -> str:
        if not previews:
            return "No actions to preview."

        parts: list[str] = []
        type_counts: dict[str, int] = {}
        for p in previews:
            type_counts[p.action_type] = type_counts.get(p.action_type, 0) + 1

        for atype, count in type_counts.items():
            label = atype.replace("_", " ")
            parts.append(f"{count} {label}" if count > 1 else label)

        return ", ".join(parts).capitalize()
