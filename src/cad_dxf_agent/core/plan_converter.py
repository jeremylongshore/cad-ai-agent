"""Plan converter — bridges EditPlan (EPIC-07) to legacy ChangeSet.

Converts typed EditAction objects into EditOperation objects that the
existing EditEngine can apply. Preserves action order and returns an
index map for correlating results back to actions.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from ..models.cad_schema import DrawingContext
from ..models.changes_schema import ValidationResult
from ..models.ops_schema import ChangeSet, EditOperation, OpType
from ..models.plan_schema import EditAction, EditActionType, EditPlan, PlanValidationStatus
from ..models.response_schema import RiskLevel


def drawing_digest(path: str | Path) -> str:
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def changeset_to_plan(
    changeset: ChangeSet, validation: ValidationResult, *, request_id: str, source_sha256: str
) -> EditPlan:
    """Freeze the precise ordered proposal presented for review, including its layouts."""
    actions = []
    for index, op in enumerate(changeset.operations):
        action = EditAction(
            action_type=EditActionType(op.op_type.value),
            target_handle=op.target_handle,
            target_layer=op.target_layer,
            target_space=op.target_space,
            params=op.model_copy(deep=True).params,
            risk_level=RiskLevel.HIGH if op.op_type == OpType.DELETE_ENTITY else RiskLevel.LOW,
        )
        action.validation.blockers = [
            i.message for i in validation.blockers if i.operation_index == index
        ]
        action.validation.warnings = [
            i.message for i in validation.warnings if i.operation_index == index
        ]
        if action.validation.blockers:
            action.validation.status = PlanValidationStatus.BLOCKED
        elif action.validation.warnings:
            action.validation.status = PlanValidationStatus.VALID_WITH_WARNINGS
        actions.append(action)

    plan = EditPlan(
        prompt=changeset.prompt,
        request_id=request_id,
        source_sha256=source_sha256,
        actions=actions,
        operation_indices=list(range(len(actions))),
        entity_handles=[a.target_handle for a in actions if a.target_handle],
    )
    if validation.blockers:
        plan.validation_status = PlanValidationStatus.BLOCKED
        plan.blocked_reasons = [i.message for i in validation.blockers]
    elif not actions:
        plan.validation_status = PlanValidationStatus.NEEDS_CLARIFICATION
        plan.rationale = changeset.message or "No drawing operations were proposed."
    elif validation.warnings:
        plan.validation_status = PlanValidationStatus.VALID_WITH_WARNINGS
    return plan


def plan_to_changeset(
    plan: EditPlan,
    context: DrawingContext | None = None,
) -> tuple[ChangeSet, dict[int, int]]:
    """Convert an EditPlan into a ChangeSet for the legacy EditEngine.

    Returns (changeset, action_index_map) where action_index_map maps
    changeset operation index → plan action index.

    Blocked actions are skipped. REPLICATE_NOTE is converted to ADD_BLOCK
    by looking up the source entity's block_name via context.
    """
    operations: list[EditOperation] = []
    action_index_map: dict[int, int] = {}

    for action_idx, action in enumerate(plan.actions):
        if action.validation.status == PlanValidationStatus.BLOCKED:
            continue

        op = _convert_action(action, context)
        if op is not None:
            op_idx = len(operations)
            operations.append(op)
            action_index_map[op_idx] = action_idx

    changeset = ChangeSet(
        operations=operations,
        prompt=plan.prompt,
    )
    return changeset, action_index_map


def _convert_action(
    action: EditAction,
    context: DrawingContext | None,
) -> EditOperation | None:
    """Convert a single EditAction to an EditOperation."""
    op_type = (
        OpType.ADD_BLOCK
        if action.action_type == EditActionType.REPLICATE_NOTE
        else OpType(action.action_type.value)
    )

    params = dict(action.params)

    if action.action_type == EditActionType.REPLICATE_NOTE:
        params = _build_replicate_params(action, context)

    return EditOperation(
        op_type=op_type,
        target_handle=action.target_handle,
        target_layer=action.target_layer,
        target_space=action.target_space,
        params=params,
    )


def _build_replicate_params(
    action: EditAction,
    context: DrawingContext | None,
) -> dict:
    """Build ADD_BLOCK params from a REPLICATE_NOTE action."""
    params: dict = {}

    # Get block_name from source entity via context
    source_handles = action.params.get("source_handles", [])
    block_name = action.params.get("block_name", "")

    if not block_name and context and source_handles:
        for handle in source_handles:
            entity = context.get_entity_by_handle(handle)
            if entity and entity.block_name:
                block_name = entity.block_name
                break

    params["block_name"] = block_name
    params["insert_point"] = action.params.get("target_centroid", {"x": 0, "y": 0})

    return params
