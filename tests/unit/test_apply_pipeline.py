"""Tests for ApplyPipeline — applies EditPlans to DXF files (EPIC-CAD-08).

Covers SUCCESS/PARTIAL/FAILED/REJECTED status paths, approval gating,
timing metadata, save-as safety, revision notes, and multi-action plans.
"""

from __future__ import annotations

import pytest

from cad_dxf_agent.core.apply_pipeline import ApplyPipeline
from cad_dxf_agent.models.apply_schema import ApplyStatus, ApprovalDecision
from cad_dxf_agent.models.config_schema import RevisionNoteConfig
from cad_dxf_agent.models.plan_schema import (
    EditAction,
    EditActionType,
    EditPlan,
    PlanValidationStatus,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _find_handle(context, *, entity_type: str | None = None, layer: str | None = None) -> str:
    """Return the handle of the first matching entity."""
    for entity in context.entities:
        if entity_type and entity.entity_type.value != entity_type:
            continue
        if layer and entity.layer != layer:
            continue
        return entity.handle
    raise ValueError(f"No entity found: type={entity_type!r}, layer={layer!r}")


def _find_text_handle(context, text: str) -> str:
    """Return the handle of the first TEXT/MTEXT entity with matching content."""
    for entity in context.entities:
        if entity.text_content and text in entity.text_content:
            return entity.handle
    raise ValueError(f"No text entity found containing: {text!r}")


def _move_plan(
    handle: str, *, dx: float = 5.0, dy: float = 0.0, requires_approval: bool = False
) -> EditPlan:
    """Build a minimal move plan targeting the given handle."""
    return EditPlan(
        prompt="move entity",
        requires_approval=requires_approval,
        actions=[
            EditAction(
                action_type=EditActionType.MOVE_ENTITY,
                target_handle=handle,
                params={"dx": dx, "dy": dy},
            )
        ],
    )


def _edit_text_plan(handle: str, new_text: str, *, requires_approval: bool = False) -> EditPlan:
    """Build a minimal edit_text plan targeting the given handle."""
    return EditPlan(
        prompt="edit text",
        requires_approval=requires_approval,
        actions=[
            EditAction(
                action_type=EditActionType.EDIT_TEXT,
                target_handle=handle,
                params={"new_text": new_text},
            )
        ],
    )


# ---------------------------------------------------------------------------
# Test 1: valid move plan → SUCCESS, output file created
# ---------------------------------------------------------------------------


def test_move_plan_succeeds_and_creates_output(sample_dxf, sample_context, tmp_path):
    handle = _find_handle(sample_context, entity_type="LINE", layer="STRUCTURAL")
    plan = _move_plan(handle)
    output = tmp_path / "out.dxf"

    result = ApplyPipeline(sample_context).apply(plan, sample_dxf, output)

    assert result.status == ApplyStatus.SUCCESS
    assert output.exists()
    assert result.output_path == str(output)


# ---------------------------------------------------------------------------
# Test 2: valid edit_text plan → SUCCESS
# ---------------------------------------------------------------------------


def test_edit_text_plan_succeeds(sample_dxf, sample_context, tmp_path):
    handle = _find_text_handle(sample_context, "Column C-4")
    plan = _edit_text_plan(handle, "Column C-5")
    output = tmp_path / "out.dxf"

    result = ApplyPipeline(sample_context).apply(plan, sample_dxf, output)

    assert result.status == ApplyStatus.SUCCESS
    assert result.success_count == 1
    assert result.failure_count == 0


# ---------------------------------------------------------------------------
# Test 3: blocked plan → REJECTED, no output file created
# ---------------------------------------------------------------------------


def test_blocked_plan_is_rejected(sample_dxf, sample_context, tmp_path):
    handle = _find_handle(sample_context, entity_type="LINE", layer="STRUCTURAL")
    plan = EditPlan(
        prompt="blocked",
        requires_approval=False,
        validation_status=PlanValidationStatus.BLOCKED,
        blocked_reasons=["Protected layer constraint violation"],
        actions=[
            EditAction(
                action_type=EditActionType.MOVE_ENTITY,
                target_handle=handle,
                params={"dx": 1.0, "dy": 0.0},
            )
        ],
    )
    output = tmp_path / "out.dxf"

    result = ApplyPipeline(sample_context).apply(plan, sample_dxf, output)

    assert result.status == ApplyStatus.REJECTED
    assert not output.exists()
    assert "blocked" in result.summary.lower()


# ---------------------------------------------------------------------------
# Test 4: needs_clarification plan → REJECTED
# ---------------------------------------------------------------------------


def test_needs_clarification_plan_is_rejected(sample_dxf, sample_context, tmp_path):
    handle = _find_handle(sample_context, entity_type="LINE", layer="STRUCTURAL")
    plan = EditPlan(
        prompt="unclear request",
        requires_approval=False,
        validation_status=PlanValidationStatus.NEEDS_CLARIFICATION,
        actions=[
            EditAction(
                action_type=EditActionType.MOVE_ENTITY,
                target_handle=handle,
                params={"dx": 1.0, "dy": 0.0},
            )
        ],
    )
    output = tmp_path / "out.dxf"

    result = ApplyPipeline(sample_context).apply(plan, sample_dxf, output)

    assert result.status == ApplyStatus.REJECTED
    assert not output.exists()
    assert "clarification" in result.summary.lower()


# ---------------------------------------------------------------------------
# Test 5: requires_approval=True with no ApprovalDecision → REJECTED
# ---------------------------------------------------------------------------


def test_requires_approval_without_decision_is_rejected(sample_dxf, sample_context, tmp_path):
    handle = _find_handle(sample_context, entity_type="LINE", layer="STRUCTURAL")
    plan = _move_plan(handle, requires_approval=True)
    output = tmp_path / "out.dxf"

    result = ApplyPipeline(sample_context).apply(plan, sample_dxf, output, approval=None)

    assert result.status == ApplyStatus.REJECTED
    assert not output.exists()
    assert "approval" in result.summary.lower()


# ---------------------------------------------------------------------------
# Test 6: approval granted → SUCCESS
# ---------------------------------------------------------------------------


def test_approval_granted_allows_apply(sample_dxf, sample_context, tmp_path):
    handle = _find_handle(sample_context, entity_type="LINE", layer="STRUCTURAL")
    plan = _move_plan(handle, requires_approval=True)
    approval = ApprovalDecision(
        plan_id=plan.plan_id,
        approved=True,
        approved_by="engineer@example.com",
        notes="Reviewed and approved",
    )
    output = tmp_path / "out.dxf"

    result = ApplyPipeline(sample_context).apply(plan, sample_dxf, output, approval=approval)

    assert result.status == ApplyStatus.SUCCESS
    assert output.exists()


# ---------------------------------------------------------------------------
# Test 7: ApprovalDecision with approved=False → REJECTED
# ---------------------------------------------------------------------------


def test_approval_rejected_blocks_apply(sample_dxf, sample_context, tmp_path):
    handle = _find_handle(sample_context, entity_type="LINE", layer="STRUCTURAL")
    plan = _move_plan(handle, requires_approval=True)
    approval = ApprovalDecision(
        plan_id=plan.plan_id,
        approved=False,
        approved_by="reviewer@example.com",
        notes="Too broad — needs scoping",
    )
    output = tmp_path / "out.dxf"

    result = ApplyPipeline(sample_context).apply(plan, sample_dxf, output, approval=approval)

    assert result.status == ApplyStatus.REJECTED
    assert not output.exists()


# ---------------------------------------------------------------------------
# Test 8: timing metadata is populated on SUCCESS
# ---------------------------------------------------------------------------


def test_timing_metadata_populated_on_success(sample_dxf, sample_context, tmp_path):
    handle = _find_handle(sample_context, entity_type="LINE", layer="STRUCTURAL")
    plan = _move_plan(handle)
    output = tmp_path / "out.dxf"

    result = ApplyPipeline(sample_context).apply(plan, sample_dxf, output)

    assert result.total_ms is not None
    assert result.total_ms > 0
    assert result.apply_ms is not None
    assert result.apply_ms > 0
    assert result.save_ms is not None
    assert result.save_ms > 0


# ---------------------------------------------------------------------------
# Test 9: original file is unchanged after save-as (apply never mutates source)
# ---------------------------------------------------------------------------


def test_original_file_unchanged_after_apply(sample_dxf, sample_context, tmp_path):
    handle = _find_handle(sample_context, entity_type="LINE", layer="STRUCTURAL")
    plan = _move_plan(handle)
    output = tmp_path / "out.dxf"

    original_bytes = sample_dxf.read_bytes()
    ApplyPipeline(sample_context).apply(plan, sample_dxf, output)

    assert sample_dxf.read_bytes() == original_bytes, (
        "Source DXF was modified — ApplyPipeline must use save-as, never overwrite the original"
    )


# ---------------------------------------------------------------------------
# Test 10: success_count and failure_count are correct on SUCCESS
# ---------------------------------------------------------------------------


def test_success_and_failure_counts_on_success(sample_dxf, sample_context, tmp_path):
    handle = _find_handle(sample_context, entity_type="LINE", layer="STRUCTURAL")
    plan = _move_plan(handle)
    output = tmp_path / "out.dxf"

    result = ApplyPipeline(sample_context).apply(plan, sample_dxf, output)

    assert result.success_count == 1
    assert result.failure_count == 0
    assert len(result.action_results) == 1
    assert result.action_results[0].success is True


# ---------------------------------------------------------------------------
# Test 11: apply result carries the plan_id from the plan
# ---------------------------------------------------------------------------


def test_apply_result_carries_plan_id(sample_dxf, sample_context, tmp_path):
    handle = _find_handle(sample_context, entity_type="LINE", layer="STRUCTURAL")
    plan = _move_plan(handle)
    output = tmp_path / "out.dxf"

    result = ApplyPipeline(sample_context).apply(plan, sample_dxf, output)

    assert result.plan_id == plan.plan_id


# ---------------------------------------------------------------------------
# Test 12: empty plan (no actions) → FAILED
# ---------------------------------------------------------------------------


def test_empty_plan_fails(sample_dxf, sample_context, tmp_path):
    plan = EditPlan(
        prompt="nothing to do",
        requires_approval=False,
        actions=[],
    )
    output = tmp_path / "out.dxf"

    result = ApplyPipeline(sample_context).apply(plan, sample_dxf, output)

    assert result.status == ApplyStatus.FAILED
    assert not output.exists()
    assert "no operations" in result.summary.lower()


# ---------------------------------------------------------------------------
# Test 13: requires_approval=False needs no approval object
# ---------------------------------------------------------------------------


def test_no_approval_needed_when_flag_is_false(sample_dxf, sample_context, tmp_path):
    handle = _find_handle(sample_context, entity_type="LINE", layer="STRUCTURAL")
    plan = _move_plan(handle, requires_approval=False)
    output = tmp_path / "out.dxf"

    # Explicitly pass no approval object — should not be rejected
    result = ApplyPipeline(sample_context).apply(plan, sample_dxf, output, approval=None)

    assert result.status == ApplyStatus.SUCCESS


# ---------------------------------------------------------------------------
# Test 14: revision notes are generated when RevisionNoteConfig is provided
# ---------------------------------------------------------------------------


def test_revision_notes_generated_when_config_provided(sample_dxf, sample_context, tmp_path):
    handle = _find_handle(sample_context, entity_type="LINE", layer="STRUCTURAL")
    plan = _move_plan(handle)
    revision_config = RevisionNoteConfig(enabled=True)
    output = tmp_path / "out.dxf"

    result = ApplyPipeline(sample_context).apply(
        plan, sample_dxf, output, revision_config=revision_config
    )

    assert result.status == ApplyStatus.SUCCESS
    # Revision note text should be set (may be empty string if no text was generated,
    # but the field should not be None on a successful apply with config enabled)
    assert result.revision_note is not None


# ---------------------------------------------------------------------------
# Test 15: multiple actions in one plan → all applied, counts match
# ---------------------------------------------------------------------------


def test_multiple_actions_all_applied(sample_dxf, sample_context, tmp_path):
    line_handle = _find_handle(sample_context, entity_type="LINE", layer="STRUCTURAL")
    text_handle = _find_text_handle(sample_context, "Column C-4")
    mtext_handle = _find_text_handle(sample_context, "Footing detail note")

    plan = EditPlan(
        prompt="batch edit",
        requires_approval=False,
        actions=[
            EditAction(
                action_type=EditActionType.MOVE_ENTITY,
                target_handle=line_handle,
                params={"dx": 10.0, "dy": 5.0},
            ),
            EditAction(
                action_type=EditActionType.EDIT_TEXT,
                target_handle=text_handle,
                params={"new_text": "Column C-99"},
            ),
            EditAction(
                action_type=EditActionType.EDIT_TEXT,
                target_handle=mtext_handle,
                params={"new_text": "Updated footing note"},
            ),
        ],
    )
    output = tmp_path / "out.dxf"

    result = ApplyPipeline(sample_context).apply(plan, sample_dxf, output)

    assert result.status == ApplyStatus.SUCCESS
    assert result.success_count == 3
    assert result.failure_count == 0
    assert len(result.action_results) == 3
    assert all(ar.success for ar in result.action_results)
    assert output.exists()


def test_partial_execution_preserves_existing_delivery(
    sample_dxf, sample_context, tmp_path, monkeypatch
):
    from cad_dxf_agent.core.edit_engine import EditEngine
    from cad_dxf_agent.models.ops_schema import AppliedChange

    handle = _find_handle(sample_context, entity_type="LINE", layer="STRUCTURAL")
    plan = _move_plan(handle)
    plan.actions.append(plan.actions[0].model_copy(deep=True))
    original = sample_dxf.read_bytes()
    output = tmp_path / "reviewed.dxf"
    output.write_bytes(original)

    def partial(self, changeset):
        return [
            AppliedChange(operation=changeset.operations[0], success=True),
            AppliedChange(operation=changeset.operations[1], success=False),
        ]

    monkeypatch.setattr(EditEngine, "apply_changeset", partial)
    applied = ApplyPipeline(sample_context).apply(plan, sample_dxf, output)
    assert applied.status == ApplyStatus.PARTIAL and not applied.output_path
    assert (applied.success_count, applied.failure_count) == (1, 1)
    assert output.read_bytes() == sample_dxf.read_bytes() == original


@pytest.mark.parametrize(
    ("unit_code", "dx", "dy", "distance"),
    [
        (4, 250, 0, "250 (millimeters)"),
        (6, -3, 4, "5 (meters)"),
        (2, 12, 0, "12 (feet)"),
        (1, 23.875, 0, "23.875 (inches)"),
        (21, 0, -0.0001, "0.0001 (us survey feet)"),
        (0, 1, 0, "1 (drawing units)"),
        (99, 1, 0, "1 (drawing units)"),
    ],
)
def test_saved_move_note_matches_geometry_and_layout(tmp_path, unit_code, dx, dy, distance):
    import ezdxf

    from cad_dxf_agent.core.dxf_reader import load_dxf

    source, output = tmp_path / "source.dxf", tmp_path / "edited.dxf"
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = unit_code
    handle = doc.modelspace().add_line((0, 0), (1, 2)).dxf.handle
    sheet = doc.layouts.get("Layout1").add_line((0, 0), (5, 5)).dxf.handle
    doc.saveas(source)
    original = source.read_bytes()
    plan = _move_plan(handle, dx=dx, dy=dy, requires_approval=True)
    # Older providers can omit the target space even for a paper-space handle.
    plan.actions.append(_move_plan(sheet, dx=3, dy=4).actions[0])
    result = ApplyPipeline(load_dxf(source)).apply(
        plan,
        source,
        output,
        approval=ApprovalDecision(plan_id=plan.plan_id, approved=True),
        revision_config=RevisionNoteConfig(),
    )
    assert result.status == ApplyStatus.SUCCESS
    assert source.read_bytes() == original
    edited = ezdxf.readfile(output)
    assert tuple(edited.entitydb[handle].dxf.start) == (dx, dy, 0)
    assert tuple(edited.entitydb[sheet].dxf.start) == (3, 4, 0)
    note = edited.modelspace().query('MTEXT[layer=="AI_REV_NOTES"]').first.plain_text()
    assert note == result.revision_note
    assert f"(dx {dx}, dy {dy}), distance {distance}" in note
    assert "(dx 3, dy 4), distance 5 (layout units)" in note


def test_r12_delivery_keeps_long_revision_note_in_native_text(tmp_path):
    import ezdxf

    from cad_dxf_agent.core.dxf_reader import load_dxf

    source, output = tmp_path / "r12.dxf", tmp_path / "approved.dxf"
    doc = ezdxf.new("R12")
    handle = doc.modelspace().add_line((0, 0), (1, 0)).dxf.handle
    doc.saveas(source)
    original = source.read_bytes()
    plan = _move_plan(handle, dx=2, dy=0, requires_approval=True)
    plan.actions.extend(_move_plan(handle, dx=2, dy=0).actions[0] for _ in range(7))
    result = ApplyPipeline(load_dxf(source)).apply(
        plan,
        source,
        output,
        approval=ApprovalDecision(plan_id=plan.plan_id, approved=True),
        revision_config=RevisionNoteConfig(),
    )
    assert result.status == ApplyStatus.SUCCESS and not result.warnings
    assert source.read_bytes() == original
    edited = ezdxf.readfile(output)
    assert edited.dxfversion == doc.dxfversion
    assert edited.entitydb[handle].dxf.start.x == 16
    texts = list(edited.modelspace().query('TEXT[layer=="AI_REV_NOTES"]'))
    assert len(texts) > 1
    assert all(len(t.dxf.text.encode("ascii")) <= 255 for t in texts)
    assert texts[0].dxf.insert.y > texts[1].dxf.insert.y
    assert "".join(t.dxf.text for t in texts) == result.revision_note
    assert result.revision_note.count("distance 2 (drawing units)") == 8
