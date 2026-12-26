"""Keep native VERTEX identities and dimension picks across a classic path edit."""

from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.core.comparison.applier import RevisionApplier
from cad_dxf_agent.core.comparison.approval import build_initial_approvals
from cad_dxf_agent.core.dimension_delivery import replay_delivery
from cad_dxf_agent.core.dimension_regeneration import DimensionError
from cad_dxf_agent.core.dimensions import inspect_dimensions
from cad_dxf_agent.core.edit_engine import EditEngine
from cad_dxf_agent.models.comparison_schema import RevisionOp, RevisionOpType
from cad_dxf_agent.models.ops_schema import EditOperation, OpType

PLATE = Path(__file__).parents[1] / "fixtures/revision/dimensions/classic-plate.dxf"


def scale(handle="31"):
    return EditOperation(
        op_type=OpType.SCALE_ENTITY, target_handle=handle, params={"factor": 1.25, "cx": 0, "cy": 0}
    )


def records(path):
    return [
        (v.dxf.handle, v.dxf.location, v.dxf.start_width, v.dxf.end_width, v.dxf.bulge)
        for v in path.vertices
    ]


@pytest.mark.parametrize("mode", ["model", "paper", "mirrored"])
def test_issued_plate_tracks_both_ends_of_the_closing_edge(tmp_path, mode):
    doc = ezdxf.readfile(PLATE)
    if mode == "paper":
        for entity in list(doc.modelspace()):
            doc.modelspace().move_to_layout(entity, doc.layout())
    if mode == "mirrored":
        plate = doc.entitydb["31"]
        plate.dxf.extrusion = (0, 0, -1)
        for v in plate.vertices:
            v.dxf.location = v.dxf.location.replace(x=-v.dxf.location.x)
    source = tmp_path / "source.dxf"
    doc.saveas(source)
    engine = EditEngine(source)
    assert engine.apply_operation(scale()).success
    output = engine.save(tmp_path / "issued.dxf")
    receipt = replay_delivery(source, output, [], None)
    updates = receipt.dimension_updates
    assert [u.after for u in updates] == pytest.approx([100, 20, 125, 110])
    assert [u.labels for u in updates] == [["100"], ["20"], ["125"], ["110"]]
    closing = updates[0].endpoints[0]
    assert (closing.edge, closing.start_vertex, closing.end_vertex) == (4, "36", "33")
    assert updates[2].definition_points["defpoint2"] == (0, 0, 0)
    assert updates[3].definition_points["defpoint"] == (-10, 0, 0)
    issued = ezdxf.readfile(output)
    plate = issued.entitydb["31"]
    assert [v.dxf.handle for v in plate.vertices] == ["33", "34", "35", "36"]
    assert list(plate.points_in_wcs())[2] == (100, 75, 0)
    assert records(plate)[1][2:] == (1.25, 2.5, 0.25)
    assert (plate.dxf.default_start_width, plate.dxf.default_end_width) == (0.5, 0.75)
    assert records(issued.entitydb["37"]) == records(doc.entitydb["37"])
    assert issued.layers.get("Survey").is_locked()
    saved = receipt.model_dump(mode="json")
    saved["dimension_updates"][0]["endpoints"][0]["start_vertex"] = "35"
    with pytest.raises(DimensionError, match="receipt differs"):
        replay_delivery(source, output, [], saved)
    assert issued.entitydb.reset_handle(plate.vertices[0], "FFFF")
    issued.saveas(output)
    with pytest.raises(DimensionError, match="identity"):
        replay_delivery(source, output, [], None)


@pytest.mark.parametrize(
    "damage",
    [2, 4, 8, 16, 64, "fit", "owner", "layer", "elevation", "delete", "locked", "vertex", "seqend"],
)
def test_unsupported_and_child_edits_leave_geometry_intact(damage):
    engine = EditEngine(PLATE)
    path = engine.doc.entitydb["31"]
    op = scale()
    if isinstance(damage, int):
        path.dxf.flags |= damage
    elif damage == "fit":
        path.vertices[1].dxf.flags = 1
    elif damage == "owner":
        path.vertices[1].dxf.owner = "37"
    elif damage == "layer":
        path.vertices[1].dxf.layer = "Survey"
    elif damage == "elevation":
        path.dxf.elevation = (0, 0, 1)
    elif damage == "delete":
        op = EditOperation(op_type=OpType.DELETE_ENTITY, target_handle="31")
    else:
        op = scale({"locked": "37", "vertex": "34", "seqend": "32"}[damage])
    before = records(path)
    result = engine.apply_operation(op)
    assert not result.success
    assert path.is_alive and records(path) == before and not engine.dimension_updates


@pytest.mark.parametrize("failure", ["count", "closure", "collapsed", "zero clearance", "child"])
def test_linked_failure_restores_all_records_and_keeps_independent_move(failure):
    doc = ezdxf.readfile(PLATE)
    other = doc.modelspace().add_line((200, 0), (210, 0))
    plate = doc.entitydb["31"]
    before = records(plate)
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
            op_type=RevisionOpType.MOVE if failure == "child" else RevisionOpType.MODIFY_GEOMETRY,
            change_index=0,
            target_handle="34" if failure == "child" else "31",
            target_layer="0",
            forward={"dx": 5}
            if failure == "child"
            else {
                "new_points": [dict(x=x, y=y, z=0) for x, y in points],
                "polyline": {
                    "closed": failure != "closure",
                    "classic_2d": True,
                    "default_start_width": 3,
                    "default_end_width": 5,
                    "extrusion": (0, 0, 1),
                    "vertex_shape": [(1, 2, -0.125)] * len(points),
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
    assert plate.is_closed and records(plate) == before
    assert (plate.dxf.default_start_width, plate.dxf.default_end_width) == (0.4, 0.6)
    assert other.dxf.start == (205, 0, 0)
    assert inspect_dimensions(doc, "", edited=["31"]) == report
