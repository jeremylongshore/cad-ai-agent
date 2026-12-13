"""Reopen reviewed native arcs and compare their world geometry with the source."""

import hashlib
import json
import math

import ezdxf
import pytest
from ezdxf.math import OCS, Matrix44, Vec3, arc_angle_span_deg

from cad_dxf_agent.cli.main import main
from cad_dxf_agent.core.comparison.changelog import generate_changelog
from cad_dxf_agent.core.comparison.diff_overlay import write_diff_overlay
from cad_dxf_agent.core.comparison.engine import ComparisonEngine
from cad_dxf_agent.core.comparison.revision_ops import comparison_result_to_ops
from cad_dxf_agent.models.comparison_schema import AlignmentConfig, ComparisonConfig

PICKS = ["--control-points", "0,0:50.8,0", "10,0:50.8,254"]


def registered_pair(tmp_path, start, end, *, edit):
    master, revision = tmp_path / "issued.dxf", tmp_path / "revision.dxf"
    doc = ezdxf.new(units=ezdxf.units.IN)
    model = doc.modelspace()
    model.add_line((0, 0), (10, 0))
    if edit:
        model.add_arc((3, 5, 2), 2, 30, 60)
    doc.saveas(master)
    if edit:
        model.delete_entity(model.query("ARC").first)
    plane = Vec3(1, 2, -3).normalize()
    model.add_arc(
        OCS(plane).from_wcs((4, 6, 3)),
        3,
        start,
        end,
        dxfattribs={"extrusion": plane, "thickness": -0.5},
    )
    forward = Matrix44.z_rotate(math.pi / 2) @ Matrix44.translate(2, 0, 0) @ Matrix44.scale(25.4)
    for entity in model:
        entity.transform(forward)
    doc.units = ezdxf.units.MM
    doc.saveas(revision)
    inverse = forward.copy()
    inverse.inverse()
    return master, revision, inverse


@pytest.mark.parametrize(
    ("start", "end", "edit"), [(320, 55, False), (320, 55, True), (0, 360, False), (0, 0, False)]
)
def test_registered_delivery_and_overlays(tmp_path, start, end, edit):
    master, revision, inverse = registered_pair(tmp_path, start, end, edit=edit)
    saved = master.read_bytes(), revision.read_bytes()
    (source,) = ezdxf.readfile(revision).modelspace().query("ARC")
    fresh, packet = tmp_path / "delivered.dxf", tmp_path / "packet"
    args = [str(master), str(revision), *PICKS, "--approve-all"]
    assert main(["apply", *args, "--output", str(fresh)]) == 1
    assert main(["bundle", *args, "--output-dir", str(packet)]) == 1
    receipt = json.loads((packet / "run_metadata.json").read_text())
    delivery = packet / receipt["output_drawing"]["filename"]
    assert receipt["output_drawing"]["sha256"] == hashlib.sha256(delivery.read_bytes()).hexdigest()
    assert receipt["master_hash"] == hashlib.sha256(saved[0]).hexdigest()
    assert receipt["revision_hash"] == hashlib.sha256(saved[1]).hexdigest()
    assert receipt["failure_count"] == 0
    config = ComparisonConfig(
        alignment=AlignmentConfig(
            enabled=True,
            control_point_units="native",
            control_points=[((0, 0), (50.8, 0)), ((10, 0), (50.8, 254))],
        )
    )
    result = ComparisonEngine().compare(master, revision, config)
    assert result.summary["unchanged"] == result.total_changes == 1
    if edit:
        description = generate_changelog(result).entries[0].description
        for field in ("start angle", "end angle", "arc plane", "thickness"):
            assert field in description
        geom, attrs = comparison_result_to_ops(result)
        assert {"extrusion", "start_angle", "end_angle"} <= geom.forward.keys()
        assert {"extrusion", "start_angle", "end_angle"} <= geom.reverse.keys()
        assert set(attrs.forward) == {"radius", "thickness"}
    snapshot_overlay = tmp_path / "snapshot.dxf"
    write_diff_overlay(master, result, snapshot_overlay)
    for path in [fresh, delivery, packet / "diff_overlay.dxf", snapshot_overlay]:
        doc = ezdxf.readfile(path)
        assert doc.units == ezdxf.units.IN
        if path in [fresh, delivery]:
            (line,) = doc.modelspace().query("LINE")
            assert line.dxf.start == (0, 0, 0) and line.dxf.end == (10, 0, 0)
            (arc,) = doc.modelspace().query("ARC")
        else:
            layer = "AI_MODIFIED" if edit else "AI_ADDED"
            arcs = doc.modelspace().query(f'ARC[layer=="{layer}"]')
            # A modified overlay includes the original curve as well.
            (arc,) = [e for e in arcs if math.isclose(e.dxf.radius, 3)]
        for actual, expected in (
            (arc.ocs().to_wcs(arc.dxf.center), source.ocs().to_wcs(source.dxf.center)),
            (arc.start_point, source.start_point),
            (arc.end_point, source.end_point),
        ):
            assert tuple(actual) == pytest.approx(tuple(inverse.transform(expected)))
        assert tuple(arc.dxf.extrusion) == pytest.approx(
            tuple(inverse.transform_direction(source.dxf.extrusion).normalize())
        )
        assert arc.dxf.thickness == pytest.approx(source.dxf.thickness / 25.4)
        assert arc.dxf.radius == pytest.approx(source.dxf.radius / 25.4)
        assert arc_angle_span_deg(arc.dxf.start_angle, arc.dxf.end_angle) == pytest.approx(
            arc_angle_span_deg(start, end)
        )
    assert (master.read_bytes(), revision.read_bytes()) == saved


def test_reordered_concentric_curves_have_no_proposed_changes(tmp_path, capsys):
    before, after = tmp_path / "before.dxf", tmp_path / "after.dxf"
    records = [(3, 320, 55), (9, 95, 265), (3, 95, 265), (3, 0, 0), (3, 0, 360)]
    for path, arcs in [(before, records), (after, reversed(records))]:
        doc = ezdxf.new()
        for radius, start, end in arcs:
            doc.modelspace().add_arc((3, 6), radius, start, end)
        doc.saveas(path)
    assert main(["--json", "dry-run", str(before), str(after)]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["unchanged"] == len(records)
    assert data["ops"] == []


def test_invalid_radius_preserves_previous_delivery(tmp_path, capsys):
    master, revision, _ = registered_pair(tmp_path, 10, 55, edit=False)
    doc = ezdxf.readfile(revision)
    doc.modelspace().query("ARC").first.dxf.radius = 0
    doc.saveas(revision)
    issued = tmp_path / "issued-again.dxf"
    issued.write_bytes(master.read_bytes())
    assert (
        main(
            ["apply", str(master), str(revision), *PICKS, "--approve-all", "--output", str(issued)]
        )
        == 2
    )
    assert "positive radius" in capsys.readouterr().err
    assert issued.read_bytes() == master.read_bytes()


def test_rotating_an_unchanged_tilted_arc_creates_no_operations(tmp_path, capsys):
    master, revision, _ = registered_pair(tmp_path, 320, 55, edit=False)
    doc = ezdxf.readfile(master)
    normal = Vec3(1, 2, -3).normalize()
    doc.modelspace().add_arc(
        OCS(normal).from_wcs((4, 6, 3)),
        3,
        320,
        55,
        dxfattribs={"extrusion": normal, "thickness": -0.5},
    )
    doc.saveas(master)
    assert main(["--json", "dry-run", str(master), str(revision), *PICKS]) == 0
    review = json.loads(capsys.readouterr().out)
    assert review["summary"]["unchanged"] == 2
    assert review["ops"] == []
