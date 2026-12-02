"""Reopen overlays from the comparison engine and inspect their native geometry."""

import ezdxf
import pytest
from ezdxf.enums import TextEntityAlignment
from ezdxf.math import Vec3

from cad_dxf_agent.core.comparison.diff_overlay import write_diff_overlay
from cad_dxf_agent.core.comparison.engine import ComparisonEngine
from cad_dxf_agent.models.comparison_schema import AlignmentConfig, ComparisonConfig


def _export(tmp_path, original, revised, config=None):
    master, revision = tmp_path / "master.dxf", tmp_path / "revision.dxf"
    original.saveas(master)
    revised.saveas(revision)
    source_bytes = (master.read_bytes(), revision.read_bytes())
    engine = ComparisonEngine()
    result = engine.compare(master, revision, config)
    outputs = engine.generate_outputs(master, revision, result, tmp_path / "out")
    assert (master.read_bytes(), revision.read_bytes()) == source_bytes
    assert outputs.diff_overlay_path is not None
    overlay = ezdxf.readfile(outputs.diff_overlay_path)
    return result, overlay


def test_native_lines_in_all_change_layers(tmp_path):
    master, revision = ezdxf.new(), ezdxf.new()
    for doc in (master, revision):
        for layer in ("GRID", "SURVEY", "PIPE", "OLD", "NEW"):
            doc.layers.add(layer)
        doc.modelspace().add_line((0, 0, 7), (10, 0, 7), dxfattribs={"layer": "GRID"})
    for doc, dx, height in [(master, 0, 9), (revision, 2, 18)]:
        doc.modelspace().add_line((20 + dx, 0, -4), (30 + dx, 0, 6), dxfattribs={"layer": "SURVEY"})
        doc.modelspace().add_line(
            (50, 0, 12 - height), (55, 0, height), dxfattribs={"layer": "PIPE"}
        )
    master.modelspace().add_line((100, 0, 1), (100, 2, 7), dxfattribs={"layer": "OLD"})
    revision.modelspace().add_line((200, 0, 3), (201, 1, 5), dxfattribs={"layer": "NEW"})
    result, overlay = _export(tmp_path, master, revision, ComparisonConfig(tolerance=8))
    assert result.summary == dict(added=1, removed=1, moved=1, modified=1, unchanged=1)

    def endpoints(layer):
        return {
            (tuple(e.dxf.start), tuple(e.dxf.end))
            for e in overlay.modelspace().query(f'LINE[layer=="{layer}"]')
        }

    assert endpoints("AI_MOVED") == {((22, 0, -4), (32, 0, 6)), ((25, 0, 1), (27, 0, 1))}
    assert endpoints("AI_MODIFIED") == {((50, 0, 3), (55, 0, 9)), ((50, 0, -6), (55, 0, 18))}
    assert endpoints("AI_REMOVED") == {((100, 0, 1), (100, 2, 7))}
    assert endpoints("AI_ADDED") == {((200, 0, 3), (201, 1, 5))}


def test_native_curves_blocks_and_text_retain_their_definitions(tmp_path):
    master, revision = ezdxf.new(), ezdxf.new()
    for doc, length in [(master, 1), (revision, 9)]:
        doc.blocks.new("VALVE").add_line((0, 0, 0), (length, 0, 2))
    master.modelspace().add_blockref("VALVE", (0, 0, 0))
    msp = revision.modelspace()
    msp.add_blockref("VALVE", (140, 120, 3))
    normal = Vec3(0, 1, 1).normalize()
    msp.add_ellipse((25, 18, 12), (6, 0, 0), 0.4, 0.3, 1.9, dxfattribs={"extrusion": normal})
    msp.add_arc((20, 30, 8), 4, 12, 76, dxfattribs={"extrusion": normal})
    msp.add_polyline3d([(0, 8, 5), (9, 16, -3), (11, 6, 7)])
    revision.styles.new("SURVEY_LABEL", dxfattribs={"font": "romans.shx"})
    msp.add_text("Riser", dxfattribs={"height": 2.4, "style": "SURVEY_LABEL"}).set_placement(
        (3, 4, 5), (8, 9, 10), align=TextEntityAlignment.ALIGNED
    )
    _, overlay = _export(tmp_path, master, revision)
    adds = overlay.modelspace().query('*[layer=="AI_ADDED"]')
    ellipse = adds.query("ELLIPSE").first
    assert ellipse.dxf.center == (25, 18, 12)
    assert ellipse.dxf.major_axis == (6, 0, 0)
    assert ellipse.dxf.extrusion.isclose(normal)
    assert (ellipse.dxf.start_param, ellipse.dxf.end_param, ellipse.dxf.ratio) == (0.3, 1.9, 0.4)
    arc = adds.query("ARC").first
    assert arc.dxf.center == (20, 30, 8)
    assert arc.dxf.extrusion.isclose(normal)
    assert (arc.dxf.start_angle, arc.dxf.end_angle) == (12, 76)
    poly = adds.query("POLYLINE").first
    assert poly.is_3d_polyline
    assert list(poly.points_in_wcs()) == [(0, 8, 5), (9, 16, -3), (11, 6, 7)]
    text = adds.query("TEXT").first
    assert text.get_placement() == (TextEntityAlignment.ALIGNED, (3, 4, 5), (8, 9, 10))
    assert text.dxf.height == 2.4
    assert overlay.styles.get(text.dxf.style).dxf.font == "romans.shx"
    insert = adds.query("INSERT").first
    assert insert.dxf.insert == (140, 120, 3)
    assert overlay.blocks.get(insert.dxf.name)[0].dxf.end == (9, 0, 2)
    assert overlay.blocks.get("VALVE")[0].dxf.end == (1, 0, 2)


def test_registered_overlay_converts_xyz_before_rotating_and_translating(tmp_path):
    master, revision = ezdxf.new(units=ezdxf.units.MM), ezdxf.new(units=ezdxf.units.CM)
    master.modelspace().add_point((0, 0, 0))
    revision.modelspace().add_line((1, 2, -3), (4, 5, 6))
    config = ComparisonConfig(
        alignment=AlignmentConfig(
            enabled=True, control_points=[((100, 200), (0, 0)), ((100, 210), (10, 0))]
        )
    )
    result, overlay = _export(tmp_path, master, revision, config)
    assert result.alignment_result.confidence > 0
    line = overlay.modelspace().query('LINE[layer=="AI_ADDED"]').first
    assert line.dxf.start.isclose((80, 210, -30))
    assert line.dxf.end.isclose((50, 240, 60))


def test_native_overlay_rejects_changed_source_and_preserves_prior_export(tmp_path):
    master, revision = ezdxf.new(), ezdxf.new()
    line = revision.modelspace().add_line((1, 2, 3), (5, 6, 7))
    result, _ = _export(tmp_path, master, revision)
    output = tmp_path / "out" / "diff_overlay.dxf"
    prior = output.read_bytes()
    line.dxf.end = (10, 20, 30)
    revision.saveas(tmp_path / "revision.dxf")
    with pytest.raises(ValueError, match="source drawing changed"):
        write_diff_overlay(
            tmp_path / "master.dxf", result, output, revision_path=tmp_path / "revision.dxf"
        )
    assert output.read_bytes() == prior


def test_displacement_uses_world_coordinates_for_inclined_curves(tmp_path):
    master, revision = ezdxf.new(), ezdxf.new()
    normal = Vec3(0, 1, 1).normalize()
    circles = [
        doc.modelspace().add_circle(center, 4, dxfattribs={"extrusion": normal})
        for doc, center in [(master, (1, 3, 6)), (revision, (3, 3, 6))]
    ]
    _, overlay = _export(tmp_path, master, revision, ComparisonConfig(tolerance=4))
    marks = overlay.modelspace().query('*[layer=="AI_MOVED"]')
    assert marks.query("CIRCLE").first.dxf.extrusion.isclose(normal)
    arrow = marks.query("LINE").first
    assert arrow.dxf.start.isclose(circles[0].ocs().to_wcs((1, 3, 6)))
    assert arrow.dxf.end.isclose(circles[1].ocs().to_wcs((3, 3, 6)))
