import math

import ezdxf
import pytest

from cad_dxf_agent.core.comparison.applier import RevisionApplier
from cad_dxf_agent.core.comparison.engine import ComparisonEngine
from cad_dxf_agent.core.comparison.revision_ops import comparison_result_to_ops
from cad_dxf_agent.models.comparison_schema import (
    ApprovalDecision,
    ApprovalSet,
    ApprovalStatus,
    RevisionOp,
)


def test_direction_edits_survive_forward_and_reverse_replay(tmp_path):
    original, revised, replay = (
        tmp_path / f"{name}.dxf" for name in ("original", "revised", "replay")
    )
    doc = ezdxf.new()
    model = doc.modelspace()
    doc.blocks.new("DOOR").add_line((0, 0), (1, 0))
    block = model.add_blockref("DOOR", (10, 0), dxfattribs={"rotation": 15})
    text = model.add_text("ROOM", dxfattribs={"insert": (20, 0), "rotation": 10})
    mtext = model.add_mtext("LEVEL", dxfattribs={"insert": (30, 0), "text_direction": (0, 1, 0)})
    ellipse = model.add_ellipse((40, 0), (3, 0), 0.5, start_param=0.2, end_param=2.1)
    model.add_line((0, 3), (5, 3))
    doc.saveas(original)
    block.dxf.rotation = -30
    text.dxf.rotation = 60
    mtext.set_rotation(45)
    ellipse.dxf.major_axis = (0, 3, 0)
    ellipse.dxf.end_param = 2.4
    doc.saveas(revised)

    engine = ComparisonEngine()
    result = engine.compare(original, revised)
    assert result.summary["modified"] == 4
    assert result.total_changes == 4
    ops = comparison_result_to_ops(result)
    assert len(ops) == 4
    ops = [RevisionOp.model_validate_json(op.model_dump_json()) for op in ops]
    approvals = ApprovalSet(
        decisions=[ApprovalDecision(op_id=o.op_id, status=ApprovalStatus.APPROVED) for o in ops]
    )
    forward = ezdxf.readfile(original)
    applied = RevisionApplier(forward).apply(ops, approvals)
    assert all(item.success for item in applied.applied)
    forward.saveas(replay)
    assert engine.compare(revised, replay).total_changes == 0
    # Check native DXF values independently of the comparison classifier.
    assert forward.entitydb[block.dxf.handle].dxf.rotation % 360 == pytest.approx(330)
    assert forward.entitydb[text.dxf.handle].dxf.rotation == pytest.approx(60)
    assert forward.entitydb[mtext.dxf.handle].get_rotation() == pytest.approx(45)
    assert tuple(forward.entitydb[ellipse.dxf.handle].dxf.major_axis) == (0, 3, 0)
    reverse = [op.model_copy(update={"forward": op.reverse}) for op in ops]
    undo = ezdxf.readfile(replay)
    assert all(item.success for item in RevisionApplier(undo).apply(reverse, approvals).applied)
    undo.saveas(replay)
    assert engine.compare(original, replay).total_changes == 0
    assert undo.entitydb[mtext.dxf.handle].get_rotation() == pytest.approx(90)


@pytest.mark.parametrize("start,end", [(0, math.tau), (0.2, 3.5)])
def test_opposite_ellipse_axes_with_equivalent_parameterization(tmp_path, start, end):
    master, revision = tmp_path / "master.dxf", tmp_path / "revision.dxf"
    doc = ezdxf.new()
    ellipse = doc.modelspace().add_ellipse((0, 0), (3, 0), 0.5, start_param=start, end_param=end)
    doc.saveas(master)
    ellipse.dxf.major_axis = (-3, 0, 0)
    if end != math.tau:
        ellipse.dxf.start_param = (start + math.pi) % math.tau
        ellipse.dxf.end_param = (end + math.pi) % math.tau
    doc.saveas(revision)
    assert ComparisonEngine().compare(master, revision).total_changes == 0


@pytest.mark.parametrize("start,end", [(0, math.tau), (0.2, 3.5)])
def test_circular_ellipse_with_changed_parameter_origin(tmp_path, start, end):
    before, after = tmp_path / "before.dxf", tmp_path / "after.dxf"
    doc = ezdxf.new()
    ellipse = doc.modelspace().add_ellipse((0, 0), (3, 0), 1.0, start_param=start, end_param=end)
    doc.saveas(before)
    ellipse.dxf.major_axis = (0, 3, 0)
    if end != math.tau:
        ellipse.dxf.start_param = (start - math.pi / 2) % math.tau
        ellipse.dxf.end_param = (end - math.pi / 2) % math.tau
    doc.saveas(after)
    assert ComparisonEngine().compare(before, after).total_changes == 0


def test_ellipse_plane_edit_replays_native_extrusion(tmp_path):
    master, revision = tmp_path / "m.dxf", tmp_path / "r.dxf"
    doc = ezdxf.new()
    ellipse = doc.modelspace().add_ellipse((0, 0), (3, 0), 0.5)
    doc.saveas(master)
    ellipse.dxf.extrusion = (0, 1, 0)
    doc.saveas(revision)
    (op,) = comparison_result_to_ops(ComparisonEngine().compare(master, revision))
    assert tuple(op.forward["extrusion"]) == (0, 1, 0)
    assert tuple(op.reverse["extrusion"]) == (0, 0, 1)
    original = ezdxf.readfile(master)
    approvals = ApprovalSet(
        decisions=[ApprovalDecision(op_id=op.op_id, status=ApprovalStatus.APPROVED)]
    )
    assert RevisionApplier(original).apply([op], approvals).applied[0].success
    assert tuple(original.entitydb[ellipse.dxf.handle].dxf.extrusion) == (0, 1, 0)
