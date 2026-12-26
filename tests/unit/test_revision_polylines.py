import json
import math

import ezdxf
import pytest

from cad_dxf_agent.core.comparison.applier import RevisionApplier
from cad_dxf_agent.core.comparison.engine import ComparisonEngine
from cad_dxf_agent.core.comparison.revision_ops import comparison_result_to_ops
from cad_dxf_agent.core.takeoff_comparison import compare_takeoff
from cad_dxf_agent.models.comparison_schema import (
    ApprovalDecision,
    ApprovalSet,
    ApprovalStatus,
    RevisionOp,
    RevisionOpType,
)


def apply(doc, ops):
    approvals = ApprovalSet(
        decisions=[ApprovalDecision(op_id=o.op_id, status=ApprovalStatus.APPROVED) for o in ops]
    )
    return RevisionApplier(doc).apply(ops, approvals).applied


def native(entity):
    return (
        entity.closed,
        entity.dxf.get("const_width", 0),
        entity.dxf.elevation,
        [tuple(p) for p in entity.get_points("xyseb")],
    )


def test_curvature_quantity_diff_overlay_and_reversible_operation(tmp_path):
    master, revision, replay = [tmp_path / f"{k}.dxf" for k in ("m", "r", "replay")]
    drawing = ezdxf.new()
    drawing.units = ezdxf.units.FT
    pl = drawing.modelspace().add_lwpolyline(
        [(0, 0, 0.1, 0.3, 0), (10, 0, 0, 0, 0)], format="xyseb", dxfattribs={"elevation": 8}
    )
    drawing.saveas(master)
    original = native(pl)
    pl[0] = (0, 0, 0.1, 0.3, 1)
    drawing.saveas(revision)
    assert compare_takeoff(master, revision, unit="ft").rows[0].delta == 5.71
    engine = ComparisonEngine()
    result = engine.compare(master, revision)
    assert result.summary["modified"] == 1
    assert "vertex_shape" in result.changes[0].modifications
    engine.generate_outputs(master, revision, result, tmp_path / "review")
    overlay = ezdxf.readfile(tmp_path / "review/diff_overlay.dxf")
    assert [native(e) for e in overlay.modelspace().query('LWPOLYLINE[layer=="AI_MODIFIED"]')] == [
        original,
        native(pl),
    ]
    (op,) = comparison_result_to_ops(result)
    op = RevisionOp.model_validate(json.loads(op.model_dump_json()))
    working = ezdxf.readfile(master)
    assert apply(working, [op])[0].success
    assert native(working.entitydb[pl.dxf.handle]) == native(pl)
    working.saveas(replay)
    assert engine.compare(revision, replay).total_changes == 0
    assert apply(working, [op.model_copy(update={"forward": op.reverse})])[0].success
    assert native(working.entitydb[pl.dxf.handle]) == original


def test_closure_width_elevation_and_vertex_insertion_replay(tmp_path):
    m, r = tmp_path / "before.dxf", tmp_path / "after.dxf"
    doc = ezdxf.new()
    poly = doc.modelspace().add_lwpolyline(
        [(0, 0, 0), (10, 0, 1)], format="xyb", dxfattribs={"elevation": 4}
    )
    doc.saveas(m)
    poly.closed = True
    poly.dxf.const_width = 2
    poly.dxf.elevation = 6
    poly.append_points([(5, 4, 0.4, 0.2, -0.6)], format="xyseb")
    doc.saveas(r)
    (op,) = comparison_result_to_ops(ComparisonEngine().compare(m, r))
    restored = ezdxf.readfile(m)
    assert apply(restored, [op])[0].success
    assert native(restored.entitydb[poly.dxf.handle]) == native(poly)


def test_legacy_point_edit_and_invalid_segment_payload_are_nondestructive(tmp_path):
    path = tmp_path / "before.dxf"
    doc = ezdxf.new()
    poly = doc.modelspace().add_lwpolyline(
        [(0, 0, 0.5, 0.3, 1), (10, 0, 0, 0, -0.5)],
        format="xyseb",
        close=True,
        dxfattribs={"elevation": 7},
    )
    doc.saveas(path)
    poly[0] = (0, 0, 0, 0, 0)
    after = tmp_path / "after.dxf"
    doc.saveas(after)
    (op,) = comparison_result_to_ops(ComparisonEngine().compare(path, after))
    restored = ezdxf.readfile(path)
    old = restored.entitydb[poly.dxf.handle]
    invalid = op.model_copy(
        update={
            "forward": {
                "new_points": op.forward["new_points"],
                "polyline": {"vertex_shape": [(0, 0, 0)]},
            }
        }
    )
    original = native(old)
    assert not apply(restored, [invalid])[0].success and native(old) == original
    legacy = op.model_copy(
        update={"forward": {"new_points": [{"x": 0, "y": 3}, {"x": 10, "y": 3}]}}
    )
    assert apply(restored, [legacy])[0].success
    assert native(old)[:3] == original[:3]
    assert [p[2:] for p in old.get_points("xyseb")] == [p[2:] for p in original[3]]
    assert old[0][1] == 3


def test_added_and_restored_native_polyline(tmp_path):
    a, b = tmp_path / "a.dxf", tmp_path / "b.dxf"
    doc = ezdxf.new()
    doc.saveas(a)
    poly = doc.modelspace().add_lwpolyline(
        [(0, 0, 0.5, 1, 1), (4, 0, 0, 0, 1)],
        format="xyseb",
        close=True,
        dxfattribs={"elevation": 12},
    )
    doc.saveas(b)
    for left, right in [(a, b), (b, a)]:
        (op,) = comparison_result_to_ops(ComparisonEngine().compare(left, right))
        if op.op_type.value == "delete":
            op = op.model_copy(update={"op_type": RevisionOpType.ADD, "forward": op.reverse})
        target = ezdxf.readfile(a)
        assert apply(target, [op])[0].success
        assert native(target.modelspace().query("LWPOLYLINE").first) == native(poly)


def test_equivalent_units_and_unused_final_segment(tmp_path):
    a, b = tmp_path / "a.dxf", tmp_path / "b.dxf"
    for path, unit, scale, last in [(a, ezdxf.units.FT, 1, 0), (b, ezdxf.units.IN, 12, 1)]:
        doc = ezdxf.new()
        doc.units = unit
        doc.modelspace().add_lwpolyline(
            [(0, 0, scale, 2 * scale, 1), (10 * scale, 0, 0, 0, last)], format="xyseb"
        )
        doc.saveas(path)
    assert ComparisonEngine().compare(a, b).total_changes == 0


def test_coincident_chords_match_curves_after_entity_reordering(tmp_path):
    paths = [tmp_path / "before.dxf", tmp_path / "after.dxf"]
    for path, bulges in zip(paths, [(1, -1), (-1, 1)], strict=True):
        doc = ezdxf.new()
        for bulge in bulges:
            doc.modelspace().add_lwpolyline([(0, 0, bulge), (10, 0, 0)], format="xyb")
        doc.saveas(path)
    assert ComparisonEngine().compare(*paths).total_changes == 0


def test_registered_planar_polyline_preserves_segment_shapes(tmp_path):
    from ezdxf.math import Matrix44

    from cad_dxf_agent.models.comparison_schema import AlignmentConfig, ComparisonConfig

    a, b = tmp_path / "a.dxf", tmp_path / "b.dxf"
    doc = ezdxf.new()
    poly = doc.modelspace().add_lwpolyline(
        [(0, 0, 0.3, 0.6, 1), (5, 0, 0, 0, -1)],
        format="xyseb",
        close=True,
        dxfattribs={"elevation": 4},
    )
    doc.saveas(a)

    poly.transform(Matrix44.z_rotate(math.pi / 2) @ Matrix44.translate(100, 200, 0))
    doc.saveas(b)
    config = ComparisonConfig(
        alignment=AlignmentConfig(
            enabled=True, control_points=[((0, 0), (100, 200)), ((10, 0), (100, 210))]
        )
    )
    assert ComparisonEngine().compare(a, b, config).total_changes == 0


def test_added_tilted_polyline_preserves_plane_and_vertices_in_world_space(tmp_path):
    from ezdxf.math import Vec3

    a, b = tmp_path / "a.dxf", tmp_path / "b.dxf"
    doc = ezdxf.new()
    doc.saveas(a)
    poly = doc.modelspace().add_lwpolyline(
        [(0, 0, 0.2, 0.3, 1), (10, 2, 0, 0, -1)],
        format="xyseb",
        close=True,
        dxfattribs={"extrusion": Vec3(0, 1, 1).normalize(), "elevation": 5},
    )
    doc.saveas(b)
    result = ComparisonEngine().compare(a, b)
    working = ezdxf.readfile(a)
    assert apply(working, comparison_result_to_ops(result))[0].success
    out = working.modelspace().query("LWPOLYLINE").first
    assert out.dxf.extrusion.isclose(poly.dxf.extrusion)
    assert all(
        i.isclose(j) for i, j in zip(out.vertices_in_wcs(), poly.vertices_in_wcs(), strict=True)
    )
    assert list(out.get_points("seb")) == list(poly.get_points("seb"))


@pytest.mark.parametrize("command", ["diff", "dry-run"])
def test_json_with_overlay_is_one_machine_readable_document(tmp_path, capsys, command):
    from cad_dxf_agent.cli.main import main

    before, after = tmp_path / "b.dxf", tmp_path / "a.dxf"
    doc = ezdxf.new()
    poly = doc.modelspace().add_lwpolyline([(0, 0, 0), (10, 0, 0)], format="xyb")
    doc.saveas(before)
    poly[0] = (0, 0, 0, 0, 1)
    doc.saveas(after)
    out = tmp_path / "artifacts"
    assert main(["--json", command, str(before), str(after), "--output-dir", str(out)]) == 1
    streams = capsys.readouterr()
    assert json.loads(streams.out)
    assert str(out) in streams.err
    assert (out / "diff_overlay.dxf").is_file()
