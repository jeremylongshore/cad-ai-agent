"""Tests for the deterministic planner pattern matching."""

from __future__ import annotations

import pytest

from cad_dxf_agent.llm.deterministic_planner import deterministic_plan
from cad_dxf_agent.models.ops_schema import OpType

# Shared drawing context with known handles
SAMPLE_CONTEXT = {
    "entities": [
        {"handle": "A1", "type": "LINE", "layer": "STRUCTURAL"},
        {"handle": "B2", "type": "TEXT", "layer": "NOTES", "text": "Grid A"},
        {"handle": "C3", "type": "INSERT", "layer": "STRUCTURAL", "block_name": "COLUMN"},
    ],
    "layers": [
        {"name": "STRUCTURAL", "protected": False},
        {"name": "NOTES", "protected": False},
    ],
    "blocks": ["COLUMN"],
}


class TestDeterministicDelete:
    def test_delete_by_handle(self):
        result = deterministic_plan("delete entity A1", SAMPLE_CONTEXT)
        assert result is not None
        assert result.op_count == 1
        assert result.operations[0].op_type == OpType.DELETE_ENTITY
        assert result.operations[0].target_handle == "A1"

    def test_delete_case_insensitive(self):
        result = deterministic_plan("Delete Entity a1", SAMPLE_CONTEXT)
        assert result is not None
        assert result.operations[0].target_handle == "A1"

    def test_delete_unknown_handle_returns_none(self):
        result = deterministic_plan("delete entity ZZ99", SAMPLE_CONTEXT)
        assert result is None


class TestDeterministicMove:
    def test_move_by_offset(self):
        result = deterministic_plan("move A1 by (10.5, -3.0)", SAMPLE_CONTEXT)
        assert result is not None
        assert result.op_count == 1
        op = result.operations[0]
        assert op.op_type == OpType.MOVE_ENTITY
        assert op.target_handle == "A1"
        assert op.params["dx"] == 10.5
        assert op.params["dy"] == -3.0

    def test_move_integer_offsets(self):
        result = deterministic_plan("move B2 by (24, 0)", SAMPLE_CONTEXT)
        assert result is not None
        assert result.operations[0].params["dx"] == 24.0
        assert result.operations[0].params["dy"] == 0.0

    def test_move_unknown_handle_returns_none(self):
        result = deterministic_plan("move ZZ by (1, 1)", SAMPLE_CONTEXT)
        assert result is None


class TestDeterministicEditText:
    def test_edit_text_single_quotes(self):
        result = deterministic_plan("change text of B2 to 'New Label'", SAMPLE_CONTEXT)
        assert result is not None
        assert result.op_count == 1
        op = result.operations[0]
        assert op.op_type == OpType.EDIT_TEXT
        assert op.target_handle == "B2"
        assert op.params["new_text"] == "New Label"

    def test_edit_text_double_quotes(self):
        result = deterministic_plan('change text of B2 to "Updated"', SAMPLE_CONTEXT)
        assert result is not None
        assert result.operations[0].params["new_text"] == "Updated"

    def test_edit_text_unknown_handle_returns_none(self):
        result = deterministic_plan("change text of ZZ to 'test'", SAMPLE_CONTEXT)
        assert result is None


class TestDeterministicFallback:
    def test_natural_language_returns_none(self):
        result = deterministic_plan("move the footing near grid C-4 two feet east", SAMPLE_CONTEXT)
        assert result is None

    def test_empty_prompt_returns_none(self):
        result = deterministic_plan("", SAMPLE_CONTEXT)
        assert result is None

    def test_complex_prompt_returns_none(self):
        result = deterministic_plan("delete all lines on the STRUCTURAL layer", SAMPLE_CONTEXT)
        assert result is None

    def test_missing_handle_requires_clarification(self):
        result = deterministic_plan("delete entity A1", {"entities": []})
        assert result.clarification_required and not result.operations

    def test_revision_label_set(self):
        result = deterministic_plan("delete entity A1", SAMPLE_CONTEXT)
        assert result is not None
        assert result.revision_label is not None
        assert result.revision_label == "Deterministic delete: A1"


@pytest.mark.parametrize(
    "literal", ["delete entity A1", "compare revision; then move A1 by (2, 1)", "Bob's office"]
)
def test_quoted_command_words_are_label_data(literal):
    result = deterministic_plan(f'change text of B2 to "{literal}"', SAMPLE_CONTEXT)
    (edit,) = result.operations
    assert edit.op_type == OpType.EDIT_TEXT and edit.target_handle == "B2"
    assert edit.params == {"new_text": literal}


@pytest.mark.parametrize(
    "prompt",
    [
        "do not delete entity A1",
        "never move B2 by (1,2)",
        "show me how to delete entity A1",
        "delete entity A1 if the wall is temporary",
        "delete entity A1 then move A1 by (1,2)",
        "move B2 by (3,4) then delete entity FFFF",
        "move B2 by (4.2.1, 0)",
        "change text of B2 to 'unfinished",
        "move A1 by (1,2) and",
        "change text of B2 to 'x' and 'delete entity A1'",
    ],
)
def test_incomplete_or_conflicting_commands_never_leave_a_partial_plan(prompt):
    result = deterministic_plan(prompt, SAMPLE_CONTEXT)
    assert result.clarification_required and not result.operations


def test_compound_move_text_and_delete_use_native_order_and_layout():
    result = deterministic_plan(
        "Please move A1 by (+.5, -2.), then change text of B2 to 'delete entity A1'; "
        "delete entity C3.",
        {
            **SAMPLE_CONTEXT,
            "entities": [{**e, "space": "Floor 2"} for e in SAMPLE_CONTEXT["entities"]],
        },
    )
    assert [(o.op_type, o.target_handle, o.params) for o in result.operations] == [
        (OpType.MOVE_ENTITY, "A1", {"dx": 0.5, "dy": -2}),
        (OpType.EDIT_TEXT, "B2", {"new_text": "delete entity A1"}),
        (OpType.DELETE_ENTITY, "C3", {}),
    ]
    assert all(o.target_space == "Floor 2" for o in result.operations)


def test_selected_commands_and_literal_handle_do_not_escape_selection():
    scope = {**SAMPLE_CONTEXT, "selected_handles": ["B2"]}
    valid = deterministic_plan(
        "change text of B2 to 'delete entity A1' and move selected by (1,2)", scope
    )
    assert [o.target_handle for o in valid.operations] == ["B2", "B2"]
    assert deterministic_plan("move selected by (1,2)", scope).revision_label is None
    invalid = deterministic_plan("move selected by (1,2) then delete entity A1", scope)
    assert invalid.clarification_required and not invalid.operations


@pytest.mark.parametrize(
    ("command", "op_type", "params"),
    [
        ("copy A1 by (+1e1, -.5)", OpType.COPY_ENTITY, {"dx": 10, "dy": -0.5}),
        (
            "rotate A1 by 90 degrees about (3,-4)",
            OpType.ROTATE_ENTITY,
            {"angle": 90, "cx": 3, "cy": -4},
        ),
        (
            "rotate A1 by 90° cw around (3,-4)",
            OpType.ROTATE_ENTITY,
            {"angle": -90, "cx": 3, "cy": -4},
        ),
        (
            "rotate A1 by -90 deg about (3,-4)",
            OpType.ROTATE_ENTITY,
            {"angle": -90, "cx": 3, "cy": -4},
        ),
        ("scale A1 by .5x about (3, 2)", OpType.SCALE_ENTITY, {"factor": 0.5, "cx": 3, "cy": 2}),
        ("mirror A1 across x=12", OpType.MIRROR_ENTITY, {"axis": "y", "value": 12}),
        ("mirror A1 across Y = -2", OpType.MIRROR_ENTITY, {"axis": "x", "value": -2}),
    ],
)
def test_exact_planar_transform(command, op_type, params):
    (op,) = deterministic_plan(command, SAMPLE_CONTEXT).operations
    assert (op.op_type, op.target_handle, op.params) == (op_type, "A1", params)


@pytest.mark.parametrize(
    "command",
    [
        "rotate A1 by 45 degrees",
        "scale A1 by 2 about (1, )",
        "scale A1 by 0 about (0,0)",
        "copy A1 by (1e999,0)",
        "rotate A1 by -90 degrees clockwise about (0,0)",
        "mirror A1 across Z=0",
        "do not mirror A1 across x=0",
        "copy A1 by (1,0) then rotate B2 by 90",
        "mirror selected across y=1",
        "scale FFFF by 1.2 about (1,1)",
    ],
)
def test_invalid_or_incomplete_transforms_expose_no_partial_edit(command):
    plan = deterministic_plan(command, SAMPLE_CONTEXT)
    assert plan.clarification_required and not plan.operations


def test_transform_all_picks_in_order_and_preserve_native_layout():
    ctx = {
        **SAMPLE_CONTEXT,
        "selected_handles": ["B2", "A1"],
        "entities": [{**e, "space": "Sheet A"} for e in SAMPLE_CONTEXT["entities"]],
    }
    plan = deterministic_plan(
        "copy selected by (3,4) then mirror the selected entities across x=2", ctx
    )
    assert [(op.target_handle, op.op_type) for op in plan.operations] == [
        ("B2", OpType.COPY_ENTITY),
        ("A1", OpType.COPY_ENTITY),
        ("B2", OpType.MIRROR_ENTITY),
        ("A1", OpType.MIRROR_ENTITY),
    ]
    assert all(op.target_space == "Sheet A" for op in plan.operations)
    bad = deterministic_plan("copy selected by (3,4) then mirror C3 across y=1", ctx)
    assert bad.clarification_required and not bad.operations
