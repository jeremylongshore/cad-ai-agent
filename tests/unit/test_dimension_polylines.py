"""Indexed native extension points must survive approval, save and replay."""

from pathlib import Path

import ezdxf
import pytest
from ezdxf.lldxf.types import DXFTag, DXFVertex

from cad_dxf_agent.core.comparison.applier import RevisionApplier
from cad_dxf_agent.core.comparison.approval import build_initial_approvals
from cad_dxf_agent.core.dimension_delivery import replay_delivery
from cad_dxf_agent.core.dimension_regeneration import DimensionError, affected
from cad_dxf_agent.core.dimensions import inspect_dimensions
from cad_dxf_agent.core.edit_engine import EditEngine
from cad_dxf_agent.models.comparison_schema import RevisionOp, RevisionOpType
from cad_dxf_agent.models.ops_schema import EditOperation, OpType

FIXTURES = Path(__file__).parents[1] / "fixtures"
PLATE = FIXTURES / "revision/dimensions/plate.dxf"


def tags(doc, handle="48"):
    return doc.entitydb[handle].xtags.get_subclass("AcDbDimAssoc")


def scale():
    return EditOperation(
        op_type=OpType.SCALE_ENTITY, target_handle="31", params={"factor": 1.25, "cx": 0, "cy": 0}
    )


def test_cw750_detail_traces_native_segments_without_replacing_issued_graphics():
    engine = EditEngine(FIXTURES / "dxf_zoo/sourced/gds-api-cw750-details.dxf")
    report = inspect_dimensions(engine.doc, "", edited=["74DF"])
    rows = {row.handle: row for row in affected(report)}
    assert len(rows) == 5 and all(row.relation == "linked" for row in rows.values())
    assert rows["74E0"].source_summary.endswith("74DF edge 6 end · 74DF edge 5 end")
    assert rows["755C"].source_summary.endswith("74DF edge 1 start · 74DF edge 9 end")
    before = engine.doc.entitydb["74DF"].get_points()
    result = engine.apply_operation(
        EditOperation(op_type=OpType.MOVE_ENTITY, target_handle="74DF", params={"dx": 5, "dy": 0})
    )
    assert not result.success and "Saved style would change" in result.description
    assert engine.doc.entitydb["74DF"].get_points() == before


@pytest.mark.parametrize("paper", [False, True])
def test_closed_path_and_fixed_points_survive_delivery(tmp_path, paper):
    source = PLATE
    if paper:
        doc = ezdxf.readfile(source)
        for entity in list(doc.modelspace()):
            doc.modelspace().move_to_layout(entity, doc.layout())
        source = tmp_path / "sheet.dxf"
        doc.saveas(source)
    engine = EditEngine(source)
    survey = engine.doc.entitydb["32"].get_points()
    assert engine.apply_operation(scale()).success
    output = engine.save(tmp_path / "scaled.dxf")
    result = replay_delivery(source, output, [], None)
    assert result.drivers == ["31"]
    updates = result.dimension_updates
    assert [u.before for u in updates] == pytest.approx([80, 40, 100, 90])
    assert [u.after for u in updates] == pytest.approx([100, 20, 125, 110])
    assert [u.labels for u in updates] == [["100"], ["20"], ["125"], ["110"]]
    assert updates[0].endpoints[0].model_dump() == dict(
        handle="31", endpoint="end", edge=4, closed=True, vertex_count=4
    )
    assert updates[1].endpoints[1].model_dump() == dict(handle="33", endpoint="end")
    assert updates[2].definition_points["defpoint2"] == (0, 0, 0)
    assert updates[3].definition_points["defpoint"] == (-10, 0, 0)
    doc = ezdxf.readfile(output)
    assert doc.entitydb["31"][1] == pytest.approx((100, 0, 1.25, 2.5, 0.25))
    assert doc.entitydb["32"].get_points() == survey and doc.layers.get("Survey").is_locked()
    assert [tuple(v) for c, v in tags(doc, "6A") if c == 10] == [(100, 75, 0)]
    receipt = result.model_dump(mode="json")
    receipt["dimension_updates"][0]["endpoints"][0]["edge"] = 1
    with pytest.raises(DimensionError, match="receipt differs"):
        replay_delivery(source, output, [], receipt)


@pytest.mark.parametrize("corruption", ["adjacent", "placeholder", "missing"])
def test_replay_checks_exact_edge_and_written_snap(tmp_path, corruption):
    engine = EditEngine(PLATE)
    assert engine.apply_operation(scale()).success
    path = engine.save(tmp_path / "issued.dxf")
    doc = ezdxf.readfile(path)
    if corruption == "adjacent":
        # The first vertex also starts edge 1. Its coordinate alone cannot prove edge 4.
        for code, value in [(91, 1), (40, 0.0), (72, 13)]:
            tags(doc).update(DXFTag(code, value))
        assert inspect_dimensions(doc, "").dimensions[0].relation == "linked"
    elif corruption == "placeholder":
        tags(doc, "6A").update(DXFVertex(10, (0, 0, 2e50)))
    else:
        doc.modelspace().delete_entity(doc.entitydb["31"])
    doc.saveas(path)
    with pytest.raises(DimensionError, match="verification|Missing"):
        replay_delivery(PLATE, path, [], None)


@pytest.mark.parametrize(
    "damage",
    [
        "layout",
        "nested",
        "locked",
        "point",
        "delete",
        "elevation",
        (91, 5),
        (91, 0),
        (73, 1),
        (40, 0.5),
        (40, 0.0),
        (72, 13),
        (331, "32"),
    ],
)
def test_unsafe_links_do_not_move_the_plate(damage):
    engine = EditEngine(PLATE)
    doc = engine.doc
    plate = doc.entitydb["31"]
    before = plate.get_points()
    op = scale()
    if damage == "layout":
        doc.modelspace().move_to_layout(plate, doc.layout())
    elif damage == "nested":
        tags(doc).insert(tags(doc).tag_index(331), DXFTag(331, "32"))
    elif damage == "locked":
        plate.dxf.layer = "Survey"
    elif damage == "point":
        tags(doc).update(DXFVertex(10, (0, 0, 2e49)))
    elif damage == "delete":
        op = EditOperation(op_type=OpType.DELETE_ENTITY, target_handle="31")
    elif damage == "elevation":
        plate.dxf.elevation = 2
    else:
        tags(doc).update(DXFTag(*damage))
    result = engine.apply_operation(op)
    assert not result.success
    assert plate.is_alive and plate.get_points() == before and not engine.dimension_updates


@pytest.mark.parametrize("failure", ["count", "closure", "collapsed", "zero clearance"])
def test_failed_revision_restores_the_entire_path_and_keeps_independent_move(failure):
    doc = ezdxf.readfile(PLATE)
    other = doc.modelspace().add_line((200, 0), (210, 0))
    before = doc.entitydb["31"].get_points()
    report = inspect_dimensions(doc, "", edited=["31"])
    x = 120 if failure == "zero clearance" else 100
    points = [(0, 0), (x, 0), (x, 75), (0, 75)]
    if failure == "count":
        points.append((0, 40))
    if failure == "collapsed":
        points[2] = points[1]
    ops = [
        RevisionOp(
            op_id="outline",
            op_type=RevisionOpType.MODIFY_GEOMETRY,
            change_index=0,
            target_handle="31",
            target_layer="0",
            forward={
                "new_points": [dict(x=x, y=y) for x, y in points],
                "polyline": {
                    "closed": failure != "closure",
                    "vertex_shape": [(0, 0, 0)] * len(points),
                },
            },
        ),
        RevisionOp(
            op_id="other",
            op_type=RevisionOpType.MOVE,
            change_index=1,
            target_handle=other.dxf.handle,
            target_layer="0",
            forward={"dx": 5},
        ),
    ]
    result = RevisionApplier(doc).apply(ops, build_initial_approvals(ops))
    assert [r.success for r in result.applied] == [False, True]
    assert "Dimension" in result.applied[0].error
    assert doc.entitydb["31"].closed and doc.entitydb["31"].get_points() == before
    assert other.dxf.start == (205, 0, 0)
    assert inspect_dimensions(doc, "", edited=["31"]) == report
