"""Verify center-snapped dimension arrows on trimmed circular geometry."""

import json

import ezdxf
import pytest
from ezdxf.math import Vec3

from cad_dxf_agent.cli.main import main
from cad_dxf_agent.core.dimension_delivery import replay_delivery
from cad_dxf_agent.core.dimension_regeneration import DimensionError, verify_dimensions
from cad_dxf_agent.core.dimensions import inspect_dimensions
from cad_dxf_agent.core.edit_engine import EditEngine
from cad_dxf_agent.core.plan_converter import drawing_digest
from cad_dxf_agent.models.dimensions import ArcCenter
from cad_dxf_agent.models.ops_schema import ChangeSet, EditOperation, OpType
from tests.unit.test_dimension_curves import ROOT, scale

SOURCE = ROOT / "arc-mm.dxf"


def turn(angle):
    return EditOperation(
        op_type=OpType.ROTATE_ENTITY, target_handle="33", params={"angle": angle, "cx": 90, "cy": 0}
    )


def check_rim(doc, center, radius, rotation):
    arc = doc.entitydb["33"]
    assert arc.dxftype() == "ARC" and arc.dxf.center.isclose(center)
    assert arc.dxf.radius == pytest.approx(radius)
    assert arc.start_point.isclose(center + Vec3.from_deg_angle(300 + rotation, radius))
    assert arc.end_point.isclose(center + Vec3.from_deg_angle(255 + rotation, radius))
    assert doc.layers.get("Survey").is_locked()
    assert doc.entitydb["34"].dxf.end == (0, 40, 0)
    for h, directions, value, label in [
        ("5E", [0], radius, f"R{radius}"),
        ("6B", [240, 60], 2 * radius, f"%%c{2 * radius}"),
    ]:
        dim = doc.entitydb[h]
        assert dim.dxf.actual_measurement == pytest.approx(value)
        block = dim.get_geometry_block()
        assert block.query("MTEXT").first.text == label
        points = [center + Vec3.from_deg_angle(a + rotation, radius) for a in directions]
        assert dim.dxf.defpoint4.isclose(points[0])
        assert dim.dxf.defpoint.isclose(center if h == "5E" else points[1])
        for arrow, expected in zip(block.query("INSERT"), points, strict=True):
            assert arrow.dxf.insert.isclose(expected)


@pytest.mark.parametrize("units", ["in", "mm"])
def test_scale_turn_translate_and_replay_trimmed_arc(tmp_path, units):
    path = ROOT / f"arc-{units}.dxf"
    original = drawing_digest(path)
    engine = EditEngine(path)
    move = EditOperation(op_type=OpType.MOVE_ENTITY, target_handle="33", params={"dx": 7, "dy": -3})
    results = engine.apply_changeset(ChangeSet(operations=[scale(), turn(45), move]))
    assert all(r.success for r in results)
    issued = engine.save(tmp_path / "issued.dxf")
    check_rim(ezdxf.readfile(issued), Vec3(97, -3), 30, 45)
    receipt = replay_delivery(path, issued, [], None)
    assert receipt.drivers == ["33"] and receipt.dimension_updates == engine.dimension_updates
    saved = receipt.model_dump(mode="json")
    assert replay_delivery(path, issued, [], saved) == receipt
    for update in receipt.dimension_updates:
        assert update.points == [(97, -3, 0)]
        (pick,) = update.endpoints
        assert isinstance(pick, ArcCenter) and pick.sweep == pytest.approx(315)
        assert pick.start_angle == pytest.approx(-15)
    saved["dimension_updates"][0]["endpoints"][0]["start_angle"] = 300
    with pytest.raises(DimensionError, match="differs"):
        replay_delivery(path, issued, [], saved)
    assert drawing_digest(path) == original


def test_rotation_alone_is_a_driver_even_at_fixed_center(tmp_path):
    engine = EditEngine(SOURCE)
    assert engine.apply_operation(turn(90)).success
    path = engine.save(tmp_path / "turned.dxf")
    check_rim(ezdxf.readfile(path), Vec3(90, 0), 20, 90)
    assert replay_delivery(SOURCE, path, [], None).drivers == ["33"]


@pytest.mark.parametrize("problem", ["radial", "diameter", "full", "zero", "locked", "tilt"])
def test_ambiguous_arc_refuses_entire_batch(problem):
    engine = EditEngine(SOURCE)
    dxf = engine.doc.entitydb["33"].dxf
    if problem == "radial":
        dxf.start_angle = 1
    elif problem == "diameter":
        dxf.end_angle = 239
    elif problem == "full":
        dxf.end_angle = 660
    elif problem == "zero":
        dxf.end_angle = 300
    elif problem == "locked":
        dxf.layer = "Survey"
    else:
        dxf.extrusion = (0, 1, 0)
    rows = inspect_dimensions(engine.doc, "", edited=["33"]).dimensions
    if problem in ("radial", "diameter"):
        assert (
            "dimension point outside the ARC sweep" in rows[2 if problem == "radial" else 3].review
        )
    results = engine.apply_changeset(ChangeSet(operations=[scale(), turn(30)]))
    assert not any(r.success for r in results)
    assert engine.doc.entitydb["33"].dxf.radius == 20
    assert not engine.dimension_updates


@pytest.mark.parametrize("problem", ["trim", "rotation", "text"])
def test_saved_delivery_cannot_hide_a_changed_sweep_or_stale_label(tmp_path, problem):
    engine = EditEngine(SOURCE)
    assert engine.apply_operation(scale()).success
    path = engine.save(tmp_path / "altered.dxf")
    doc = ezdxf.readfile(path)
    arc = doc.entitydb["33"]
    if problem == "trim":
        arc.dxf.end_angle = 250
    elif problem == "rotation":
        arc.dxf.start_angle += 2
        arc.dxf.end_angle += 2
    else:
        doc.entitydb["5E"].get_geometry_block().query("MTEXT").first.text = "R20"
    doc.saveas(path)
    with pytest.raises(DimensionError):
        verify_dimensions(path, engine.dimension_updates)
    with pytest.raises(DimensionError):
        replay_delivery(SOURCE, path, [], None)


def test_revision_bundle_reopens_trimmed_arc(tmp_path):
    doc = ezdxf.readfile(SOURCE)
    doc.entitydb["33"].dxf.radius = 30
    revised = tmp_path / "revised.dxf"
    doc.saveas(revised)
    out = tmp_path / "bundle"
    assert (
        main(["bundle", str(SOURCE), str(revised), "--approve-all", "--output-dir", str(out)]) == 1
    )
    report = json.loads((out / "run_metadata.json").read_bytes())
    assert report["dimension_verification"]["status"] == "verified"
    issued = out / report["output_drawing"]["filename"]
    assert drawing_digest(issued) == report["output_drawing"]["sha256"]
    check_rim(ezdxf.readfile(issued), Vec3(90, 0), 30, 0)


def test_short_arc_across_zero_accepts_radius_only():
    doc = ezdxf.readfile(SOURCE)
    arc = doc.entitydb["33"]
    arc.dxf.start_angle, arc.dxf.end_angle = 345, 15
    rows = {r.handle: r for r in inspect_dimensions(doc, "", edited=["33"]).dimensions}
    assert rows["5E"].relation == "linked"
    assert rows["5E"].associations[0].endpoints[0].sweep == 30
    assert "dimension point outside the ARC sweep" in rows["6B"].review


def test_approved_trim_cannot_issue_a_stale_dimension(tmp_path, capsys):
    doc = ezdxf.readfile(SOURCE)
    doc.entitydb["33"].dxf.end_angle = 250
    trimmed = tmp_path / "trimmed.dxf"
    doc.saveas(trimmed)
    output = tmp_path / "issued.dxf"
    args = ["apply", str(SOURCE), str(trimmed), "--approve-all", "--output", str(output)]
    assert main(args) == 2
    log = capsys.readouterr()
    assert "ARC sweep changed" in log.out + log.err
    assert not output.exists()
