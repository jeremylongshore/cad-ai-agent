"""Ordinate drivers, local reference axes and delivery readback."""

from pathlib import Path

import ezdxf
import pytest
from ezdxf.lldxf.types import DXFTag, DXFVertex

from cad_dxf_agent.cli.main import main
from cad_dxf_agent.core.dimension_delivery import replay_delivery
from cad_dxf_agent.core.dimension_regeneration import DimensionError, verify_dimensions
from cad_dxf_agent.core.dimensions import inspect_dimensions
from cad_dxf_agent.core.edit_engine import EditEngine
from cad_dxf_agent.models.ops_schema import ChangeSet, EditOperation, OpType

SHEET = Path(__file__).parents[1] / "fixtures/revision/dimensions/ordinate.dxf"


def move(handle, dx, dy):
    return EditOperation(
        op_type=OpType.MOVE_ENTITY, target_handle=handle, params={"dx": dx, "dy": dy}
    )


def both():
    return ChangeSet(operations=[move("32", 15, -5), move("31", 5, 2)])


def tags(doc, handle):
    return doc.entitydb[handle].xtags.get_subclass("AcDbDimAssoc")


def test_two_drivers_keep_unlinked_points_fixed_and_replay(tmp_path):
    original = SHEET.read_bytes()
    engine = EditEngine(SHEET)
    assert all(r.success for r in engine.apply_changeset(both()))
    output = engine.save(tmp_path / "moved.dxf")
    doc = ezdxf.readfile(output)
    assert not doc.audit().has_errors
    assert SHEET.read_bytes() == original
    assert doc.layers.get("Survey").is_locked()
    assert doc.entitydb["33"].dxf.center == (50, 45, 0)
    assert doc.entitydb["32"].dxf.center == (65, 40, 0)
    assert doc.entitydb["31"].dxf.start == (15, 22, 0)
    assert doc.entitydb["41"].dxf.defpoint == (10, 20, 0)
    assert doc.entitydb["4E"].dxf.defpoint2 == (95, 12, 0)
    assert doc.entitydb["34"].dxf.defpoint3.isclose((73, 70))
    assert doc.entitydb["41"].dxf.defpoint3.isclose((97, 34))
    assert [tuple(v) for c, v in tags(doc, "40") if c == 10] == [(15, 22, 0), (65, 40, 0)]
    assert [tuple(v) for c, v in tags(doc, "4D") if c == 10] == [(65, 40, 0)]
    assert [tuple(v) for c, v in tags(doc, "5A") if c == 10] == [(15, 22, 0)]
    receipt = replay_delivery(SHEET, output, [], None)
    assert receipt.drivers == ["31", "32"]
    assert receipt.dimension_updates == engine.dimension_updates
    assert [r.kind for r in receipt.dimension_updates] == ["ordinate X", "ordinate Y", "ordinate X"]
    assert [r.flags for r in receipt.dimension_updates] == [3, 2, 1]
    assert [r.before for r in receipt.dimension_updates] == pytest.approx([40, 25, 85])
    assert [r.after for r in receipt.dimension_updates] == [50, 20, 80]
    assert [r.labels for r in receipt.dimension_updates] == [["50"], ["20"], ["FIELD"]]
    assert receipt == replay_delivery(SHEET, output, [], receipt.model_dump(mode="json"))


@pytest.mark.parametrize(("dx", "dy", "expected"), [(-40, -25, [0, 0]), (-50, -45, [10, 20])])
def test_crossing_the_origin_retains_absolute_reading(tmp_path, dx, dy, expected):
    engine = EditEngine(SHEET)
    assert engine.apply_changeset(ChangeSet(operations=[move("32", dx, dy)]))[0].success
    assert [u.after for u in engine.dimension_updates] == expected
    assert [u.labels[0] for u in engine.dimension_updates] == list(map(str, expected))
    engine.save(tmp_path / "cross.dxf")


def test_rotated_frame_uses_local_axis_after_revision_apply(tmp_path):
    doc = ezdxf.readfile(SHEET)
    doc.units = 1
    for key, value in [("34", 25), ("41", 40)]:
        dim = doc.entitydb[key]
        dim.dxf.horizontal_direction = -90
        dim.dxf.actual_measurement = value
        dim.render()
    source = tmp_path / "inches.dxf"
    doc.saveas(source)
    revision = tmp_path / "change.dxf"
    doc.entitydb["32"].dxf.center = (65, 40, 0)
    doc.saveas(revision)
    issued = tmp_path / "issued.dxf"
    assert (
        main(["apply", str(source), str(revision), "--approve-all", "--output", str(issued)]) == 1
    )
    check = ezdxf.readfile(issued)
    assert check.units == 1
    updates = replay_delivery(source, issued, [], None).dimension_updates
    assert [r.angle for r in updates] == pytest.approx([90, 90])
    assert [r.after for r in updates] == pytest.approx([20, 55])
    assert [r.labels for r in updates] == [["20"], ["55"]]


@pytest.mark.parametrize(
    "case",
    [
        "mask",
        "nested",
        "wrong snap",
        "center",
        "lock",
        "missing",
        "manual",
        "elevation",
        "leader",
        "cross layout",
        "stale",
        "axis",
    ],
)
def test_bad_ordinate_refuses_entire_batch(case):
    engine = EditEngine(SHEET)
    doc = engine.doc
    dim = doc.entitydb["41"]
    link = tags(doc, "4D")
    if case == "mask":
        link.update(DXFTag(90, 4))
    elif case == "nested":
        link.update(DXFTag(91, 1))
    elif case == "wrong snap":
        link.update(DXFTag(72, 1))
    elif case == "center":
        link.update(DXFVertex(10, (51, 45, 0)))
    elif case == "lock":
        dim.dxf.layer = "Survey"
    elif case == "missing":
        dim.dxf.discard("defpoint3")
    elif case == "manual":
        dim.dxf.dimtype |= 128
    elif case == "elevation":
        dim.dxf.defpoint = (10, 20, 1)
    elif case == "leader":
        dim.dxf.defpoint3 = (50, 55, 0)
    elif case == "cross layout":
        doc.modelspace().move_to_layout(doc.entitydb["32"], doc.layout())
    elif case == "stale":
        dim.dxf.actual_measurement = 24
    else:
        dim.dxf.dimtype |= 64
    row = inspect_dimensions(doc, "", edited=["32"]).dimensions[1]
    assert row.review
    assert all(not r.success for r in engine.apply_changeset(both()))
    assert engine.doc.entitydb["31"].dxf.start == (10, 20, 0)
    assert engine.doc.entitydb["32"].dxf.center == (50, 45, 0)
    assert not engine.dimension_updates


@pytest.mark.parametrize(
    "case", ["axis", "frame", "origin", "leader", "midpoint", "graphic", "snap"]
)
def test_reopened_delivery_requires_frame_leader_and_sources(tmp_path, case):
    engine = EditEngine(SHEET)
    assert all(r.success for r in engine.apply_changeset(both()))
    path = engine.save(tmp_path / "output.dxf")
    doc = ezdxf.readfile(path)
    dim = doc.entitydb["34"]
    if case == "axis":
        dim.dxf.dimtype ^= 64
    elif case == "frame":
        dim.dxf.horizontal_direction = 180
    elif case == "origin":
        dim.dxf.defpoint = (11, 22, 0)
    elif case == "leader":
        dim.dxf.defpoint3 = (73, 77, 0)
    elif case == "midpoint":
        dim.dxf.text_midpoint = (1, 1, 0)
    elif case == "graphic":
        dim.get_geometry_block().query("LINE").first.dxf.start = (90, 41, 0)
    else:
        tags(doc, "40").update(DXFTag(331, "33"))
    doc.saveas(path)
    with pytest.raises(DimensionError):
        verify_dimensions(path, engine.dimension_updates)


def test_paper_layout_ordinates_stay_with_their_drivers(tmp_path):
    doc = ezdxf.readfile(SHEET)
    for entity in list(doc.modelspace()):
        doc.modelspace().move_to_layout(entity, doc.layout())
    source = tmp_path / "paper.dxf"
    doc.saveas(source)
    engine = EditEngine(source)
    moves = both()
    for op in moves.operations:
        op.target_space = "Layout1"
    assert all(result.success for result in engine.apply_changeset(moves))
    issued = engine.save(tmp_path / "approved.dxf")
    receipt = replay_delivery(source, issued, [], None)
    assert [u.layout for u in receipt.dimension_updates] == ["Layout1"] * 3
    assert [u.after for u in receipt.dimension_updates] == [50, 20, 80]
    assert not ezdxf.readfile(issued).modelspace().query("DIMENSION")


def test_axis_switch_detected_for_equal_coordinates(tmp_path):
    engine = EditEngine(SHEET)
    move_to_equal = ChangeSet(operations=[move("32", -15, 0)])
    assert engine.apply_changeset(move_to_equal)[0].success
    path = engine.save(tmp_path / "equal.dxf")
    doc = ezdxf.readfile(path)
    dim = doc.entitydb["34"]
    assert dim.dxf.actual_measurement == 25
    # Keep the same scalar, and regenerate a consistent Y leader in the original block.
    dim.dxf.dimtype ^= 64
    block = dim.get_geometry_block()
    block.delete_all_entities()
    renderer = dim.override().get_renderer()
    renderer.render(block)
    renderer.finalize()
    doc.saveas(path)
    with pytest.raises(DimensionError):
        verify_dimensions(path, engine.dimension_updates)
