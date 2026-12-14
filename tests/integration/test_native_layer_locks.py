from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.core.edit_engine import EditEngine
from cad_dxf_agent.core.plan_validator import PlanValidator
from cad_dxf_agent.core.revision_notes import insert_revision_note
from cad_dxf_agent.core.validators import validate_changeset
from cad_dxf_agent.llm.tool_executor import ToolExecutor
from cad_dxf_agent.models.config_schema import RevisionNoteConfig, RuleConfig
from cad_dxf_agent.models.ops_schema import ChangeSet, EditOperation, OpType
from cad_dxf_agent.models.plan_schema import EditAction, EditActionType, EditPlan

SOURCE = Path(__file__).parents[1] / "fixtures/revision/locked-survey.dxf"


def test_lock_survives_protection_override_and_live_edit(tmp_path):
    ctx = load_dxf(SOURCE)
    rules = RuleConfig(protected_layers=[])
    assert ctx.get_protected_layers([]) == ["Survey Control"]
    tool = ToolExecutor(ctx, [])
    assert tool.execute("is_protected", {"layer": "SURVEY CONTROL"})["protected"]
    engine = EditEngine(SOURCE)
    for handle, locked in [("31", True), ("32", False)]:
        op = EditOperation(
            op_type=OpType.MOVE_ENTITY, target_handle=handle, params={"dx": 8, "dy": 0}
        )
        plan = EditPlan(
            actions=[
                EditAction(
                    action_type=EditActionType.MOVE_ENTITY, target_handle=handle, params=op.params
                )
            ]
        )
        assert PlanValidator(ctx, rules).validate(plan).is_blocked == locked
        assert validate_changeset(ChangeSet(operations=[op]), ctx, rules).valid != locked
        assert engine.apply_operation(op).success != locked
    doc = ezdxf.readfile(engine.save(tmp_path / "reviewed.dxf"))
    assert doc.layers.get("survey control").is_locked()
    assert doc.entitydb["31"].dxf.start.x == 0 and doc.entitydb["32"].dxf.start.x == 8


@pytest.mark.parametrize(
    "kind,params",
    [
        (OpType.ADD_BLOCK, {"block_name": "valve", "insert_point": {"x": 0, "y": 0}}),
        (OpType.ADD_LINE, {"start": {"x": 1, "y": 0}, "end": {"x": 2, "y": 3}}),
        (OpType.ADD_TEXT, {"insert": {"x": 1, "y": 2}, "text": "review"}),
    ],
)
def test_creation_on_locked_default_layer(tmp_path, kind, params):
    doc = ezdxf.new()
    doc.blocks.new("valve")
    doc.layers.get("0").lock()
    path = tmp_path / "default.dxf"
    doc.saveas(path)
    ctx = load_dxf(path)
    operation = EditOperation(op_type=kind, params=params)
    result = validate_changeset(
        ChangeSet(operations=[operation]), ctx, RuleConfig(protected_layers=[])
    )
    assert not result.valid and "protected layer: 0" in result.blockers[0].message
    engine = EditEngine(path)
    assert not engine.apply_operation(operation).success
    assert len(engine.msp) == 0
    plan = EditPlan(actions=[EditAction(action_type=EditActionType(kind.value), params=params)])
    assert PlanValidator(ctx).validate(plan).is_blocked
    clone = operation.model_copy(update={"target_layer": "Open"})
    assert validate_changeset(ChangeSet(operations=[clone]), ctx, RuleConfig()).valid
    assert engine.apply_operation(clone).success
    assert len(engine.msp) == 1


def test_locked_revision_note_layer(tmp_path):
    with pytest.raises(ValueError, match="layer is locked: Survey Control"):
        insert_revision_note(
            SOURCE, tmp_path / "annotated.dxf", [], RevisionNoteConfig(layer_name="Survey Control")
        )
    assert not (tmp_path / "annotated.dxf").exists()
