import ezdxf
import pytest
from ezdxf import units

from cad_dxf_agent.cli.main import main
from cad_dxf_agent.core.comparison.applier import RevisionApplier
from cad_dxf_agent.core.comparison.changelog import generate_changelog
from cad_dxf_agent.core.comparison.diff_overlay import write_diff_overlay
from cad_dxf_agent.core.comparison.engine import ComparisonEngine
from cad_dxf_agent.core.comparison.revision_ops import comparison_result_to_ops
from cad_dxf_agent.core.takeoff_comparison import compare_takeoff
from cad_dxf_agent.models.comparison_schema import (
    ApprovalDecision,
    ApprovalSet,
    ApprovalStatus,
    RevisionOp,
)


def positions(ref):
    return sorted(
        tuple(round(v, 7) for v in element.ocs().to_wcs(element.dxf.insert))
        for element in ref.multi_insert()
    )


def approve(ops):
    return ApprovalSet(
        decisions=[ApprovalDecision(op_id=op.op_id, status=ApprovalStatus.APPROVED) for op in ops]
    )


def test_rotated_array_takeoff_reconciles_to_delivery_and_undo(tmp_path):
    master, revision, delivery = (tmp_path / f"{s}.dxf" for s in ("issued", "revised", "delivery"))
    doc = ezdxf.new()
    doc.units = units.FT
    doc.blocks.new("LIGHT").add_circle((0, 0), 0.25)
    ref = doc.modelspace().add_blockref(
        "LIGHT",
        (8, 20, 5),
        dxfattribs={"rotation": 90, "xscale": -2, "column_count": 3, "column_spacing": 10},
    )
    ref.add_attrib("ID", "L-2", (8, 21, 5))
    doc.saveas(master)
    ref.dxf.row_count = 2
    ref.dxf.row_spacing = -6
    ref.dxf.column_spacing = 12
    doc.saveas(revision)
    expected = [(8, 20, 5), (8, 32, 5), (8, 44, 5), (14, 20, 5), (14, 32, 5), (14, 44, 5)]
    result = ComparisonEngine().compare(master, revision)
    assert result.total_changes == result.summary["modified"] == 1
    (op,) = comparison_result_to_ops(result)
    assert op.target_handle == ref.dxf.handle
    assert "3 placements" in op.description and "6 placements" in op.description
    assert "6 placements" in generate_changelog(result).entries[0].description
    assert (
        main(["apply", str(master), str(revision), "--approve-all", "--output", str(delivery)]) == 1
    )
    reopened = ezdxf.readfile(delivery)
    revised_array = reopened.entitydb[ref.dxf.handle]
    assert positions(revised_array) == expected
    assert revised_array.get_attrib_text("ID") == "L-2" and revised_array.dxf.xscale == -2
    (row,) = compare_takeoff(master, delivery, unit="ft").rows
    assert (row.scope, row.before, row.after, row.delta) == ("LIGHT", 3, 6, 3)
    assert row.after_items[0].entity_handles == [ref.dxf.handle]
    assert ComparisonEngine().compare(delivery, revision).total_changes == 0
    saved = RevisionOp.model_validate_json(op.model_dump_json())
    revision.unlink()
    reverse = saved.model_copy(update={"forward": saved.reverse})
    assert RevisionApplier(reopened).apply([reverse], approve([reverse])).applied[0].success
    reopened.saveas(delivery)
    assert positions(ezdxf.readfile(delivery).entitydb[ref.dxf.handle]) == [
        (8, 20, 5),
        (8, 30, 5),
        (8, 40, 5),
    ]


def test_array_spacing_in_master_units_agrees_with_native_overlay(tmp_path):
    master, revision, overlay = (tmp_path / f"{s}.dxf" for s in ("issued", "revised", "overlay"))
    for path, factor, unit in [(master, 1, units.FT), (revision, 12, units.IN)]:
        doc = ezdxf.new()
        doc.units = unit
        doc.blocks.new("LIGHT").add_line((0, 0), (factor, 0))
        ref = doc.modelspace().add_blockref(
            "LIGHT",
            (2 * factor, 3 * factor),
            dxfattribs={"column_count": 2, "column_spacing": factor, "rotation": 90},
        )
        if path == revision:
            ref.dxf.row_count = 2
            ref.dxf.row_spacing = 2 * factor
        doc.saveas(path)
    engine = ComparisonEngine()
    result = engine.compare(master, revision)
    (op,) = comparison_result_to_ops(result)
    assert op.forward["row_spacing"] == pytest.approx(2)
    assert op.forward["column_spacing"] == pytest.approx(1)
    write_diff_overlay(master, result, overlay, revision_path=revision)
    refs = sorted(
        ezdxf.readfile(overlay).modelspace().query('INSERT[layer=="AI_MODIFIED"]'),
        key=lambda e: e.mcount,
    )
    assert [positions(r) for r in refs] == [
        [(2, 3, 0), (2, 4, 0)],
        [(0, 3, 0), (0, 4, 0), (2, 3, 0), (2, 4, 0)],
    ]
    target = ezdxf.readfile(master)
    assert RevisionApplier(target).apply([op], approve([op])).applied[0].success
    assert positions(target.entitydb[op.target_handle]) == positions(refs[1])


def test_array_collapse_can_be_approved_independently_of_movement(tmp_path):
    master, revision = (tmp_path / f"{s}.dxf" for s in ("issued", "revised"))
    doc = ezdxf.new()
    doc.blocks.new("LIGHT").add_line((0, 0), (1, 0))
    ref = doc.modelspace().add_blockref(
        "LIGHT", (10, 0), dxfattribs={"row_count": 3, "row_spacing": 5}
    )
    doc.saveas(master)
    ref.translate(1, 0, 0)
    ref.dxf.discard("row_spacing")
    doc.saveas(revision)
    result = ComparisonEngine().compare(master, revision)
    assert result.total_changes == 1
    ops = comparison_result_to_ops(result)
    assert sorted(o.op_type.value for o in ops) == ["modify_attributes", "move"]
    for accepted, point, count in [("move", (11, 0, 0), 3), ("modify_attributes", (10, 0, 0), 1)]:
        target = ezdxf.readfile(master)
        applied = RevisionApplier(target).apply(
            ops, approve([op for op in ops if op.op_type.value == accepted])
        )
        assert len(applied.applied) == 1 and applied.applied[0].success
        entity = target.entitydb[ref.dxf.handle]
        assert (entity.dxf.insert, entity.mcount) == (point, count)
