"""Native angular and circular associations from issued drawing to delivery."""

import json
import math
from pathlib import Path

import ezdxf
import pytest
from ezdxf.lldxf.types import DXFTag, DXFVertex

from cad_dxf_agent.cli.main import main
from cad_dxf_agent.core.comparison.applier import RevisionApplier
from cad_dxf_agent.core.comparison.approval import build_initial_approvals, reject_op
from cad_dxf_agent.core.dimension_regeneration import DimensionError, verify_dimensions
from cad_dxf_agent.core.dimensions import inspect_dimensions
from cad_dxf_agent.core.edit_engine import EditEngine
from cad_dxf_agent.core.plan_converter import drawing_digest
from cad_dxf_agent.models.comparison_schema import RevisionOp, RevisionOpType
from cad_dxf_agent.models.ops_schema import ChangeSet, EditOperation, OpType

ROOT = Path(__file__).parents[1] / "fixtures/revision/dimensions"
MM = ROOT / "angles-mm.dxf"


def tags(doc, key):
    return doc.entitydb[key].xtags.get_subclass("AcDbDimAssoc")


def rotate(degrees):
    return EditOperation(
        op_type=OpType.ROTATE_ENTITY, target_handle="32", params={"angle": degrees}
    )


def scale():
    return EditOperation(
        op_type=OpType.SCALE_ENTITY, target_handle="33", params={"factor": 1.5, "cx": 90, "cy": 0}
    )


def check_delivery(path, units):
    doc = ezdxf.readfile(path)
    assert not doc.audit().has_errors and doc.units == units
    assert doc.layers.get("Survey").is_locked()
    assert doc.entitydb["34"].dxf.end == (0, 40, 0)
    assert doc.entitydb["32"].dxf.end.isclose((20, 20 * math.sqrt(3), 0))
    assert doc.entitydb["33"].dxf.radius == 30
    rows = inspect_dimensions(doc, "", edited=["32", "33"]).dimensions
    assert [r.relation for r in rows] == ["linked"] * 4
    assert [r.associations[0].flags for r in rows] == [15, 7, 2, 2]
    assert [r.associations[0].snaps for r in rows] == [[13, 1, 13, 1], [1, 1, 13], [3], [3]]
    for row, label, measurement, arrows in zip(
        rows,
        ["60°", "FIELD", "R30", "%%c60"],
        [math.pi / 3, math.pi / 3, 30, 60],
        [2, 2, 1, 2],
        strict=True,
    ):
        dim = doc.entitydb[row.handle]
        assert dim.dxf.actual_measurement == pytest.approx(measurement)
        block = dim.get_geometry_block()
        assert block.query("MTEXT").first.text == label
        assert len(block.query("INSERT")) == arrows
        assert dim.dxf.dimstyle == "Shop"
        assert not any("would change" in note for note in row.review)
    assert doc.entitydb["35"].dxf.defpoint5.angle_deg == pytest.approx(30)
    assert doc.entitydb["35"].dxf.defpoint5.magnitude == pytest.approx(25 * math.sqrt(2))
    assert doc.entitydb["4C"].dxf.defpoint.angle_deg == pytest.approx(30)
    assert doc.entitydb["5E"].dxf.defpoint4 == (120, 0, 0)
    assert doc.entitydb["6B"].dxf.defpoint4.isclose((75, -15 * math.sqrt(3), 0))


@pytest.mark.parametrize(("name", "units"), [("mm", 4), ("in", 1)])
def test_revision_cli_reopens_measured_angles_and_radius_attributes(tmp_path, name, units):
    source = ROOT / f"angles-{name}.dxf"
    before = drawing_digest(source)
    revised = tmp_path / "revision.dxf"
    doc = ezdxf.readfile(source)
    doc.entitydb["32"].dxf.end = (20, 20 * math.sqrt(3), 0)
    doc.entitydb["33"].dxf.radius = 30
    doc.saveas(revised)
    output = tmp_path / "approved.dxf"
    packet = tmp_path / "bundle"
    args = [str(source), str(revised), "--approve-all"]
    assert main(["apply", *args, "--output", str(output)]) == 1
    check_delivery(output, units)
    assert main(["bundle", *args, "--output-dir", str(packet)]) == 1
    meta = json.loads((packet / "run_metadata.json").read_text())
    receipt = json.loads((packet / "apply_result.json").read_text())
    assert meta["dimension_verification"]["status"] == "verified"
    updates = receipt["dimension_updates"]
    assert updates == meta["dimension_verification"]["checks"]
    assert [u["measurement_unit"] for u in updates] == ["degrees", "degrees", "drawing", "drawing"]
    assert [u["after"] for u in updates] == pytest.approx([60, 60, 30, 60])
    delivered = packet / meta["output_drawing"]["filename"]
    assert drawing_digest(delivered) == meta["output_drawing"]["sha256"]
    check_delivery(delivered, units)
    assert drawing_digest(source) == before


def test_radius_only_and_rejected_approval(tmp_path):
    doc = ezdxf.readfile(MM)
    op = RevisionOp(
        op_type=RevisionOpType.MODIFY_ATTRIBUTES,
        op_id="radius",
        change_index=0,
        target_handle="33",
        target_layer="0",
        forward={"radius": 25},
    )
    applier = RevisionApplier(doc)
    approvals = build_initial_approvals([op])
    reject_op(approvals, "radius")
    assert not applier.apply([op], approvals).dimension_updates
    assert doc.entitydb["33"].dxf.radius == 20
    result = applier.apply([op], build_initial_approvals([op]))
    assert [u.after for u in result.dimension_updates] == pytest.approx([25, 50])
    out = tmp_path / "only.dxf"
    doc.saveas(out)
    verify_dimensions(out, result.dimension_updates)


@pytest.mark.parametrize("degrees", [-90, 90, 120])
def test_collinear_or_switched_sector_rolls_back(degrees):
    engine = EditEngine(MM)
    batch = ChangeSet(operations=[scale(), rotate(degrees)])
    results = engine.apply_changeset(batch)
    assert all(not r.success and "Dimension 35" in r.description for r in results)
    assert engine.doc.entitydb["33"].dxf.radius == 20
    assert engine.doc.entitydb["32"].dxf.end == (0, 40, 0)


def test_translate_both_legs_and_circle_together(tmp_path):
    engine = EditEngine(MM)
    moves = [
        EditOperation(op_type=OpType.MOVE_ENTITY, target_handle=h, params={"dx": 7, "dy": -3})
        for h in ["32", "31", "33"]
    ]
    assert not engine.apply_operation(moves[0]).success
    assert all(r.success for r in engine.apply_changeset(ChangeSet(operations=moves)))
    doc = ezdxf.readfile(engine.save(tmp_path / "moved.dxf"))
    assert doc.entitydb["35"].dxf.defpoint5.isclose((32, 22, 0))
    assert doc.entitydb["5E"].dxf.defpoint4 == (117, -3, 0)
    assert [tuple(v) for c, v in tags(doc, "79") if c == 10] == [(97, -3, 0)]


@pytest.mark.parametrize(
    ("key", "code", "bad"),
    [
        ("4B", 90, 7),
        ("4B", 72, 2),
        ("4B", 91, 1),
        ("4B", 331, "34"),
        ("5D", 70, 1),
        ("6A", 90, 3),
        ("79", 72, 1),
        ("79", 331, "31"),
        ("6A", 75, 1),
    ],
)
def test_invalid_reference_never_applies(key, code, bad):
    engine = EditEngine(MM)
    tags(engine.doc, key).update(DXFTag(code, bad))
    outcome = engine.apply_changeset(ChangeSet(operations=[rotate(-30), scale()]))
    assert all(not r.success for r in outcome)
    assert engine.doc.entitydb["33"].dxf.radius == 20
    assert engine.doc.entitydb["32"].dxf.end == (0, 40, 0)


@pytest.mark.parametrize(
    "case",
    ["snap", "angular_point", "mask", "arc", "spoke", "degrees", "lock", "orientation", "missing"],
)
def test_refuse_changed_or_ambiguous_issued_data(case):
    engine = EditEngine(MM)
    db = engine.doc.entitydb
    if case == "snap":
        tags(engine.doc, "6A").update(DXFVertex(10, (91, 0, 0)))
    elif case == "angular_point":
        db["35"].dxf.defpoint5 = (-1, -1, 0)
    elif case == "mask":
        tags(engine.doc, "4B").append(DXFTag(90, 15))
    elif case == "arc":
        db["35"].get_geometry_block().query("ARC").first.dxf.radius = 13
    elif case == "spoke":
        db["6B"].dxf.defpoint4 = (80, -18, 0)
    elif case == "degrees":
        db["35"].dxf.actual_measurement = 90
    elif case == "lock":
        db["5E"].dxf.layer = "Survey"
    elif case == "orientation":
        db["33"].dxf.extrusion = (0, 0, -1)
    elif case == "missing":
        db["35"].dxf.discard("defpoint5")
    assert all(
        not r.success for r in engine.apply_changeset(ChangeSet(operations=[rotate(-30), scale()]))
    )


@pytest.mark.parametrize("case", ["mask", "snap", "arc", "sector"])
def test_reopen_rejects_tampering(tmp_path, case):
    engine = EditEngine(MM)
    assert all(
        r.success for r in engine.apply_changeset(ChangeSet(operations=[rotate(-30), scale()]))
    )
    saved = engine.save(tmp_path / "changed.dxf")
    doc = ezdxf.readfile(saved)
    if case == "mask":
        tags(doc, "79").update(DXFTag(90, 1))
    elif case == "snap":
        tags(doc, "4B").update(DXFTag(72, 1))
    elif case == "arc":
        doc.entitydb["35"].get_geometry_block().query("ARC").first.dxf.end_angle = 22
    else:
        doc.entitydb["35"].dxf.actual_measurement = 5 * math.pi / 3
    doc.saveas(saved)
    with pytest.raises(DimensionError):
        verify_dimensions(saved, engine.dimension_updates)


def test_dangling_owner_blocks_only_associated_driver():
    engine = EditEngine(MM)
    tags(engine.doc, "79").update(DXFTag(330, "DEAD"))
    engine.doc.entitydb["6B"].get_extension_dict().discard("ACAD_DIMASSOC")
    report = inspect_dimensions(engine.doc, "", edited=["33"])
    assert report.unassigned_associations == ["79"]
    failure = engine.apply_operation(scale())
    assert not failure.success and "owner" in failure.description
    assert engine.apply_operation(rotate(-30)).success


def test_reverse_reactor_catches_replaced_circle_even_with_coincident_geometry():
    engine = EditEngine(MM)
    alternate = engine.msp.add_circle((90, 0), 20)
    alternate.append_reactor_handle("79")
    tags(engine.doc, "79").update(DXFTag(331, alternate.dxf.handle))
    report = inspect_dimensions(engine.doc, "", edited=["33"])
    row = next(r for r in report.dimensions if r.handle == "6B")
    assert row.changed_sources == ["33"] and row.relation == "broken"
    assert row.sources == sorted(["33", alternate.dxf.handle])
    assert not engine.apply_operation(scale()).success
