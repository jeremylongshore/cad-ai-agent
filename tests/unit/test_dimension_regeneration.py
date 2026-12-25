"""Delivery checks for native LINE-driven dimensions in the issued and edited files."""

from pathlib import Path

import ezdxf
import pytest
from ezdxf.lldxf.types import DXFTag

from cad_dxf_agent.core import dimension_regeneration as regen
from cad_dxf_agent.core.apply_pipeline import ApplyPipeline
from cad_dxf_agent.core.comparison.applier import RevisionApplier
from cad_dxf_agent.core.comparison.approval import build_initial_approvals, reject_op
from cad_dxf_agent.core.comparison.verification import verify_annotations
from cad_dxf_agent.core.dimensions import inspect_dimensions
from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.core.edit_engine import EditEngine
from cad_dxf_agent.core.plan_converter import drawing_digest
from cad_dxf_agent.core.preview_builder import EditPreviewBuilder
from cad_dxf_agent.models.apply_schema import ApprovalDecision
from cad_dxf_agent.models.comparison_schema import RevisionOp, RevisionOpType
from cad_dxf_agent.models.config_schema import RevisionNoteConfig, RuleConfig
from cad_dxf_agent.models.ops_schema import ChangeSet, EditOperation, OpType
from cad_dxf_agent.models.plan_schema import EditAction, EditPlan

SHEET = Path(__file__).parents[1] / "fixtures/revision/dimensions/styled.dxf"


def move(handle="31"):
    return EditOperation(
        op_type=OpType.MOVE_ENTITY, target_handle=handle, params={"dx": 10, "dy": 0}
    )


def graphics(doc, handle):
    return list(doc.entitydb[handle].get_geometry_block())


def snaps(doc):
    return [tuple(v) for k, v in doc.entitydb["47"].xtags.get_subclass("AcDbDimAssoc") if k == 10]


@pytest.mark.parametrize("units", [1, 4])
def test_preview_repeated_edits_then_reopen_with_note(tmp_path, units):
    source, out = tmp_path / "issued.dxf", tmp_path / "approved.dxf"
    doc = ezdxf.readfile(SHEET)
    doc.units = units
    doc.saveas(source)
    before = drawing_digest(source)
    context = load_dxf(source)
    plan = EditPlan(
        source_sha256=before,
        actions=[
            EditAction(action_type="scale_entity", target_handle="31", params={"factor": 1.5}),
            EditAction(action_type="move_entity", target_handle="31", params={"dx": 3, "dy": -2}),
            EditAction(action_type="scale_entity", target_handle="79", params={"factor": 1.5}),
            EditAction(action_type="rotate_entity", target_handle="79", params={"angle": 90}),
        ],
    )
    preview = EditPreviewBuilder(context).build(plan, source_path=source)
    assert preview.status == "ready", preview.summary
    assert [
        (u.handle, u.before, round(u.after, 6), u.labels) for u in preview.dimension_updates
    ] == [("33", 120, 180, ["180"]), ("68", 120, 180, ["FIELD"]), ("7A", 50, 75, ["75"])]
    answer = ApplyPipeline(context).apply(
        plan,
        source,
        out,
        approval=ApprovalDecision(plan_id=plan.plan_id, approved=True),
        revision_config=RevisionNoteConfig(enabled=True),
    )
    assert answer.status == "success", answer.summary
    assert answer.dimension_updates == preview.dimension_updates
    assert drawing_digest(source) == before
    saved = ezdxf.readfile(out)
    assert saved.units == units and saved.layers.get("Survey").is_locked()
    assert saved.entitydb["32"].dxf.end == (120, 0, 0)
    for handle in ("48", "59", "8B"):
        assert [e.dxfattribs() for e in graphics(saved, handle)] == [
            e.dxfattribs() for e in graphics(doc, handle)
        ]
    assert snaps(saved) == [(3, -2, 0), (183, -2, 0)]
    dim = saved.entitydb["33"].dxf
    assert dim.actual_measurement == 180 and dim.defpoint == (3, 13, 0)
    assert dim.dimstyle == "Shop" and dim.geometry == "*D1"
    assert saved.entitydb["68"].dxf.text == "FIELD"
    assert [e.dxf.insert.x for e in graphics(saved, "33") if e.dxftype() == "INSERT"] == [3, 183]
    aligned = saved.entitydb["7A"].dxf
    assert aligned.angle == pytest.approx(36.86989765)
    assert aligned.defpoint2.isclose((30, 0, 0)) and aligned.defpoint3.isclose((90, 45, 0))
    assert aligned.defpoint.isclose((24, 8, 0))
    assert not saved.audit().has_errors


def test_only_one_of_two_sources_moves(tmp_path):
    engine = EditEngine(SHEET)
    other = engine.msp.add_line((120, -10), (120, 0))
    other.append_reactor_handle("47")
    tags = engine.doc.entitydb["47"].xtags.get_subclass("AcDbDimAssoc")
    index = [i for i, (k, _) in enumerate(tags) if k == 331][-1]
    tags[index] = DXFTag(331, other.dxf.handle)
    result = engine.apply_operation(move(other.dxf.handle))
    assert result.success, result.description
    assert engine.dimension_updates[0].after == 130
    assert len(engine.dimension_updates) == 1
    engine.save(tmp_path / "second.dxf")
    assert snaps(ezdxf.readfile(tmp_path / "second.dxf")) == [(0, 0, 0), (130, 0, 0)]


@pytest.mark.parametrize(
    "case", ["deleted", "collapsed", "style", "lock", "shared", "protected", "broken", "position"]
)
def test_unsafe_changes_leave_original_intact(case):
    engine = EditEngine(SHEET.with_name("shop.dxf") if case == "style" else SHEET)
    doc = engine.doc
    op = move()
    if case == "deleted":
        op = EditOperation(op_type=OpType.DELETE_ENTITY, target_handle="31")
    elif case == "collapsed":
        op = EditOperation(op_type=OpType.ROTATE_ENTITY, target_handle="31", params={"angle": 90})
    elif case == "lock":
        doc.entitydb["33"].dxf.layer = "Survey"
    elif case == "shared":
        doc.entitydb["59"].dxf.geometry = "*D1"
    elif case == "protected":
        engine.rules = RuleConfig(protected_layers=["0"])
    elif case == "broken":
        doc.entitydb["47"].xtags.get_subclass("AcDbDimAssoc").update(DXFTag(90, 1))
    elif case == "position":
        doc.entitydb["33"].dxf.dimtype |= 128
    result = engine.apply_operation(op)
    assert not result.success and "Dimension" in result.description
    assert engine.doc is doc and doc.entitydb["31"].dxf.start == (0, 0, 0)
    assert engine.dimension_updates == []


def revision_ops():
    return [
        RevisionOp(
            op_id="extend",
            op_type=RevisionOpType.MODIFY_GEOMETRY,
            change_index=0,
            target_handle="31",
            target_layer="0",
            forward={"new_points": [{"x": 0, "y": 0}, {"x": 180, "y": 0}]},
        )
    ]


def test_revision_verifies_only_approved_and_rejects_changed_labels(tmp_path):
    doc = ezdxf.readfile(SHEET)
    ops = revision_ops()
    approvals = build_initial_approvals(ops)
    reject_op(approvals, "extend")
    applier = RevisionApplier(doc)
    assert not applier.apply(ops, approvals).dimension_updates
    result = applier.apply(ops, build_initial_approvals(ops))
    assert [u.after for u in result.dimension_updates] == [180, 180], result
    path = tmp_path / "revision.dxf"
    doc.saveas(path)
    assert verify_annotations(path, ops, result)["dimension_verification"]["status"] == "verified"
    next(e for e in graphics(doc, "33") if e.dxftype() == "MTEXT").text = "120"
    doc.saveas(path)
    assert verify_annotations(path, ops, result)["dimension_verification"]["status"] == "failed"


@pytest.mark.parametrize("revision", [False, True])
def test_failure_during_second_render_restores_first(revision, monkeypatch):
    engine = EditEngine(SHEET)
    before = inspect_dimensions(engine.doc, "", edited=["31"])
    handles = [e.dxf.handle for e in graphics(engine.doc, "33")]
    rebuild = regen._rebuild

    def fail(doc, row):
        update = rebuild(doc, row)
        if row.handle == "68":
            raise RuntimeError("injected failure")
        return update

    monkeypatch.setattr(regen, "_rebuild", fail)
    if revision:
        ops = revision_ops()
        result = RevisionApplier(engine.doc).apply(ops, build_initial_approvals(ops))
        assert not result.applied[0].success and "68" in result.applied[0].error
    else:
        attempts = engine.apply_changeset(ChangeSet(operations=[move(), move()]))
        assert all(not a.success and "68" in a.description for a in attempts)
    assert engine.doc.entitydb["31"].dxf.end == (120, 0, 0)
    assert inspect_dimensions(engine.doc, "", edited=["31"]) == before
    assert [e.dxf.handle for e in graphics(engine.doc, "33")] == handles
    assert snaps(engine.doc) == [(0, 0, 0), (120, 0, 0)]
    assert not engine.doc.audit().has_errors


def test_bad_staged_measurement_preserves_previous_delivery(tmp_path, monkeypatch):
    engine = EditEngine(SHEET)
    assert engine.apply_operation(move()).success
    path = tmp_path / "delivery.dxf"
    path.write_bytes(b"previous delivery")
    save = engine.doc.saveas

    def corrupt(target):
        save(target)
        wrong = ezdxf.readfile(target)
        wrong.entitydb["33"].dxf.actual_measurement = 12345
        wrong.saveas(target)

    monkeypatch.setattr(engine.doc, "saveas", corrupt)
    with pytest.raises(regen.DimensionError, match="33"):
        engine.save(path)
    assert path.read_bytes() == b"previous delivery"


@pytest.mark.parametrize(
    ("increment", "separator", "printed"), [(0, 44, "133,3"), (0.5, 46, "133.5"), (1, 46, "133")]
)
def test_recalculate_placeholder_keep_override_and_literal(tmp_path, increment, separator, printed):
    engine = EditEngine(SHEET)
    dim = engine.doc.entitydb["33"]
    dim.dxf.text = "L=<> mm"
    style = dim.override()
    style["dimdec"] = 1
    style["dimrnd"] = float(increment)
    style["dimdsep"] = separator
    style.commit()
    dim.get_geometry_block().delete_all_entities()
    renderer = style.get_renderer()
    renderer.render(dim.get_geometry_block())
    renderer.finalize()
    op = EditOperation(op_type=OpType.SCALE_ENTITY, target_handle="31", params={"factor": 1.111})
    result = engine.apply_operation(op)
    assert result.success, result.description
    update, literal = engine.dimension_updates
    assert update.after == pytest.approx(133.32)
    assert update.labels == [f"L={printed} mm"] and literal.labels == ["FIELD"]
    path = engine.save(tmp_path / "override.dxf")
    saved = ezdxf.readfile(path).entitydb["33"]
    assert saved.override().get("dimrnd") == increment
    assert saved.override().get("dimdsep") == separator
    assert saved.override().get("dimdec") == 1 and saved.dxf.text == "L=<> mm"


def test_revision_partial_failure_keeps_independent_edit():
    doc = ezdxf.readfile(SHEET)
    other = doc.modelspace().add_line((10, 10), (30, 10))
    ops = revision_ops()
    ops[0].forward["new_points"][1]["z"] = 2
    ops.append(
        RevisionOp(
            op_id="other",
            op_type=RevisionOpType.MOVE,
            change_index=1,
            target_handle=other.dxf.handle,
            target_layer="0",
            forward={"dx": 5},
        )
    )
    result = RevisionApplier(doc).apply(ops, build_initial_approvals(ops))
    assert [r.success for r in result.applied] == [False, True]
    assert "zero-elevation" in result.applied[0].error
    assert doc.entitydb["31"].dxf.end == (120, 0, 0)
    assert other.dxf.start == (15, 10, 0) and not result.dimension_updates
