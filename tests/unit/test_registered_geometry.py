import json
import math

import ezdxf
import pytest
from ezdxf.math import Matrix44

from cad_dxf_agent.core.comparison.alignment import apply_alignment
from cad_dxf_agent.core.comparison.engine import ComparisonEngine
from cad_dxf_agent.core.comparison.revision_ops import comparison_result_to_ops
from cad_dxf_agent.models.cad_schema import EntityType, Point2D
from cad_dxf_agent.models.comparison_schema import (
    AlignmentConfig,
    AlignmentMethod,
    AlignmentResult,
    ComparisonConfig,
    GeometrySnapshot,
)


@pytest.mark.parametrize("change_elevation", [False, True])
def test_compare_rotated_model_with_elevations_and_angular_geometry(tmp_path, change_elevation):
    master, revision = tmp_path / "before.dxf", tmp_path / "after.dxf"
    doc = ezdxf.new()
    model = doc.modelspace()
    line = model.add_line((0, 0, 12), (3, 1, 12))
    model.add_arc((15, 0, 6), 3, 275, 355)
    model.add_ellipse((30, 0, 8), major_axis=(3, 4, 0), ratio=0.5)
    doc.blocks.new("MARK").add_line((0, 0), (3, 0))
    model.add_blockref("MARK", (45, 0, 5), dxfattribs={"rotation": 20})
    model.add_text("ROOF", dxfattribs={"insert": (60, 0, 9), "rotation": 15, "height": 2})
    model.add_mtext("DETAIL", dxfattribs={"insert": (75, 0, 10), "rotation": 30, "char_height": 2})
    doc.saveas(master)
    if change_elevation:
        line.translate(0, 0, 4)
    matrix = Matrix44.z_rotate(math.pi / 2) @ Matrix44.translate(100, 200, 0)
    for entity in model:
        entity.transform(matrix)
    doc.saveas(revision)
    before, after = master.read_bytes(), revision.read_bytes()
    config = ComparisonConfig(
        alignment=AlignmentConfig(
            enabled=True, control_points=[((0, 0), (100, 200)), ((10, 0), (100, 210))]
        )
    )
    result = ComparisonEngine().compare(master, revision, config)
    assert result.summary["unchanged"] == (5 if change_elevation else 6), result.summary
    assert result.total_changes == int(change_elevation)
    for change in result.changes:
        m, r = change.master_snapshot, change.revision_snapshot
        assert m and r
        if m.entity_type == EntityType.LINE and change_elevation:
            assert change.displacement.z == 4 and r.points[0].z == 16
        else:
            assert r.points[0].z == m.points[0].z
        if m.text_geometry:
            assert r.text_geometry.rotation == pytest.approx(m.text_geometry.rotation)
        for key in ["start_angle", "end_angle", "insert_rotation", "major_axis"]:
            if key in m.attributes:
                assert r.attributes[key] == pytest.approx(m.attributes[key])
    if change_elevation:
        out = tmp_path / "review"
        ComparisonEngine().generate_outputs(master, revision, result, out)
        (entry,) = json.loads((out / "changelog.json").read_text())["entries"]
        assert (entry["from_point"]["z"], entry["to_point"]["z"]) == (12, 16)
        assert "+4.0)" in (out / "changelog.txt").read_text()
        (op,) = comparison_result_to_ops(result)
        assert (op.forward["dz"], op.reverse["dz"]) == (4, -4)
        assert "4.0)" in op.description
    assert (master.read_bytes(), revision.read_bytes()) == (before, after)


def test_translation_preserves_unknown_z_and_axis_vector():
    snap = GeometrySnapshot(
        handle="1",
        entity_type=EntityType.ELLIPSE,
        layer="E",
        points=[Point2D(x=1, y=2)],
        attributes={"major_axis": (2, 4, 3), "ratio": 0.3},
    )
    saved = snap.model_dump()
    aligned = apply_alignment(
        [snap], AlignmentResult(method=AlignmentMethod.manual, confidence=1, translation=(3, 5))
    )[0]
    assert aligned.points == [Point2D(x=4, y=7)]
    assert aligned.attributes["major_axis"] == (2, 4, 3)
    assert snap.model_dump() == saved


@pytest.mark.parametrize("end, expected_span", [(360, 360), (0, 0), (30, 30)])
def test_rotating_arc_preserves_span(end, expected_span):
    from ezdxf.math import arc_angle_span_deg

    snap = GeometrySnapshot(
        handle="1",
        entity_type=EntityType.ARC,
        layer="A",
        points=[Point2D(x=3, y=2, z=7)],
        attributes={"radius": 2, "start_angle": 0, "end_angle": end},
    )
    saved = snap.model_dump()
    transform = AlignmentResult(method=AlignmentMethod.manual, confidence=1, rotation_deg=-20)
    aligned = apply_alignment([snap], transform)[0]
    start, finish = aligned.attributes["start_angle"], aligned.attributes["end_angle"]
    assert start == pytest.approx(340)
    assert arc_angle_span_deg(start, finish) == pytest.approx(expected_span)
    assert aligned.points[0].z == 7
    assert snap.model_dump() == saved


def test_equivalent_arc_bearings_and_real_sweep_changes(tmp_path):
    paths = [tmp_path / f"arc-{i}.dxf" for i in range(4)]
    for path, (start, end) in zip(paths, [(350, 10), (-10, 370), (0, 0), (0, 360)], strict=True):
        doc = ezdxf.new()
        doc.modelspace().add_arc((10, 10), 3, start, end)
        doc.saveas(path)
    engine = ComparisonEngine()
    assert engine.compare(paths[0], paths[1]).total_changes == 0
    changed = engine.compare(paths[2], paths[3])
    assert changed.summary["modified"] == 1
    assert changed.changes[0].modifications["end_angle"] == {"from": 0, "to": 360}


@pytest.mark.parametrize("reverse", [False, True])
def test_mixed_units_preview_comparison_and_overlay(tmp_path, reverse):
    from cad_dxf_agent.core.comparison.alignment import align_sources

    def original(x, y):
        return (x, y)

    def rotated_mm(x, y):
        return ((2 - y) * 25.4, (3 + x) * 25.4)

    paths = []
    for name, unit, native in [("issued", 1, original), ("revision", 4, rotated_mm)]:
        path = tmp_path / f"{name}.dxf"
        doc = ezdxf.new()
        doc.units = unit
        for a, b in [((0, 0), (10, 0)), ((10, 0), (10, 4)), ((10, 4), (0, 4))]:
            doc.modelspace().add_line(native(*a), native(*b))
        # A genuinely new mark must be placed in master coordinates in the overlay.
        if name == ("issued" if reverse else "revision"):
            doc.modelspace().add_circle(native(50, 60), 25.4 if unit == 4 else 1)
        doc.saveas(path)
        paths.append(path)
    anchors = [(original(x, y), rotated_mm(x, y)) for x, y in [(0, 0), (10, 0)]]
    if reverse:
        paths.reverse()
        anchors = [(b, a) for a, b in anchors]
    originals = [path.read_bytes() for path in paths]
    config = AlignmentConfig(enabled=True, control_points=anchors, control_point_units="native")
    preview = align_sources(*paths, config)
    assert preview.rotation_deg == pytest.approx(90 if reverse else -90)
    assert preview.translation == pytest.approx((50.8, 76.2) if reverse else (-3, 2))
    assert preview.diagnostics.rms_residual == pytest.approx(0, abs=1e-9)
    engine = ComparisonEngine()
    result = engine.compare(*paths, ComparisonConfig(alignment=config))
    assert result.alignment_result == preview
    assert config.control_points == anchors
    assert result.summary["unchanged"] == 3 and result.summary["added"] == result.total_changes == 1
    outputs = engine.generate_outputs(*paths, result, tmp_path / "review")
    marks = (
        ezdxf.readfile(outputs.diff_overlay_path).modelspace().query('CIRCLE[layer=="AI_ADDED"]')
    )
    assert len(marks) == 1
    center = rotated_mm(50, 60) if reverse else original(50, 60)
    assert tuple(marks[0].dxf.center) == pytest.approx((*center, 0))
    assert marks[0].dxf.radius == pytest.approx(25.4 if reverse else 1)
    assert [path.read_bytes() for path in paths] == originals


def test_mixed_units_automatic_alignment_and_physical_exclusion(tmp_path):
    from cad_dxf_agent.core.comparison.alignment import align_sources
    from cad_dxf_agent.models.comparison_schema import BBoxRegion, ComparisonProfile

    paths = []
    for unit, scale in [(1, 1), (4, 25.4)]:
        doc = ezdxf.new()
        doc.units = unit
        for x, y in [(2, 9), (83, 14), (60, 120), (100, 90), (30, 5)]:
            doc.modelspace().add_line((x * scale, y * scale), ((x + 6) * scale, y * scale))
        paths.append(tmp_path / f"{unit}.dxf")
        doc.saveas(paths[-1])
    config = AlignmentConfig(enabled=True)
    preview = align_sources(*paths, config)
    assert preview.method == "identity" and preview.confidence > 0.9
    region = BBoxRegion(min_x=1, min_y=7, max_x=9, max_y=11)
    result = ComparisonEngine().compare(
        *paths,
        ComparisonConfig(alignment=config, profile=ComparisonProfile(exclude_regions=[region])),
    )
    assert result.summary["unchanged"] == 4 and result.total_changes == 0
    doc.units = 0
    doc.saveas(paths[-1])
    with pytest.raises(ValueError, match="set .*INSUNITS"):
        align_sources(*paths, config)
