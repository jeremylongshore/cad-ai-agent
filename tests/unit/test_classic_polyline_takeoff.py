import json
import math
from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.core.takeoff_comparison import compare_takeoff
from cad_dxf_agent.core.takeoff_review import schedule_digest
from cad_dxf_agent.core.zone_detector import detect_zones

SOURCED = Path(__file__).parents[1] / "fixtures/dxf_zoo/sourced"


def cli_json(capsys, *args):
    assert main([*map(str, args), "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def test_nested_sourced_contours_have_individual_areas_and_no_net_total(capsys):
    path = SOURCED / "jscad-polylines.dxf"
    other = SOURCED / "jscad-2Darcs.dxf"
    original = path.read_bytes()
    zones = cli_json(capsys, "zones", path)
    assert {z["source_handles"][0]: z["area"] for z in zones["zones"]} == {"6F": 73912, "79": 89928}
    assert zones["total_area"] is None and "overlap" in zones["warnings"][0]
    assert cli_json(capsys, "summary", path)["total_area"] is None
    report = cli_json(capsys, "takeoff", path, "--unit", "mm")
    assert report["warnings"] == zones["warnings"]
    (linear,) = [item for item in report["items"] if item["category"] == "linear"]
    assert linear["entity_handles"] == ["6F", "79"] and linear["quantity"] == 2259.88
    schedule = compare_takeoff(path, other, unit="mm")
    assert schedule.version == 3 and schedule.before.unmeasured_model_entities == {}
    area = next(r for r in schedule.rows if r.category.value == "area")
    assert area.before is None and area.delta is None and area.status == "review"
    assert len(area.before_items) == 2
    # These digests were captured from commit 61d3953, before classic paths were measured.
    for v, digest in (
        (1, "087502078a784856713c4a3d98d5f6838c9cef7b11f1b5a8a01bc8d986b3884a"),
        (2, "06bf67a01d83c9e7491354b77aa984b140bc1dc77628d1ca4c5c557f5b3630b4"),
    ):
        assert schedule_digest(compare_takeoff(path, other, unit="mm", version=v)) == digest
    assert path.read_bytes() == original


@pytest.mark.parametrize("normal,world_x,world_z", [((0, 0, 1), 20, 7), ((0, 0, -1), -20, -7)])
def test_elevated_bulged_r12_boundary_and_physical_unit_refusal(
    tmp_path, capsys, normal, world_x, world_z
):
    path = tmp_path / "survey.dxf"
    doc = ezdxf.new("R12")
    entity = doc.modelspace().add_polyline2d(
        [(10, 0), (30, 0)], close=True, dxfattribs={"extrusion": normal, "elevation": (0, 0, 7)}
    )
    for v in entity.vertices:
        v.dxf.bulge = 1
    doc.saveas(path)
    (zone,) = detect_zones(load_dxf(path)).zones
    assert zone.centroid.x == pytest.approx(world_x)
    assert zone.area == pytest.approx(100 * math.pi)
    assert zone.perimeter == pytest.approx(20 * math.pi)
    assert {p.z for p in zone.boundary} == {world_z}
    assert zone.source_handles == [entity.dxf.handle]
    report = cli_json(capsys, "takeoff", path)
    (item,) = [it for it in report["items"] if it["category"] == "linear"]
    assert item["quantity"] == round(20 * math.pi, 2) and item["unit"] == "drawing_units"
    assert main(["takeoff", str(path), "--unit", "ft"]) == 2


def test_mixed_classic_modes_count_only_supported_model_paths(tmp_path, capsys):
    path = tmp_path / "mixed.dxf"
    doc = ezdxf.new(units=4)
    m = doc.modelspace()
    arc = m.add_polyline2d([(0, 0), (20, 0)])
    arc.vertices[0].dxf.bulge = 1
    arc.vertices[1].dxf.bulge = 8  # An open path has no last-to-first segment.
    tilted = m.add_polyline2d(
        [(0, 0), (3, 0), (3, 4)], close=True, dxfattribs={"extrusion": (0, 1, 1)}
    )
    fitted = m.add_polyline2d([(0, 0), (100, 0), (200, 0)])
    fitted.dxf.flags |= 4
    m.add_polyline3d([(0, 0, 0), (3, 0, 4)])
    m.add_polymesh((2, 2))
    m.add_polyface().append_face([(0, 0, 0), (0, 2, 0), (0, 0, 2)])
    doc.layout().add_polyline2d([(0, 0), (9000, 0)])
    doc.saveas(path)
    report = cli_json(capsys, "compare-takeoff", path, path, "--unit", "mm")
    assert report["before"]["unmeasured_model_entities"] == {"POLYLINE": 4}
    assert report["before"]["excluded_paper_entities"] == 1
    (row,) = report["rows"]
    assert row["before"] == row["after"] == round(10 * math.pi + 12, 2)
    assert row["before_items"][0]["entity_handles"] == [arc.dxf.handle, tilted.dxf.handle]
    assert row["status"] == "unchanged"


def test_shared_walls_and_other_layouts_do_not_create_overlaps(tmp_path):
    path = tmp_path / "neighbours.dxf"
    doc = ezdxf.new(units=4)
    square = [(0, 0), (4, 0), (4, 4), (0, 4)]
    doc.modelspace().add_polyline2d(square, close=True)
    doc.modelspace().add_lwpolyline([(x + 4, y) for x, y in square], close=True)
    doc.layout().add_polyline2d(square, close=True)
    doc.saveas(path)
    zones = detect_zones(load_dxf(path))
    assert zones.zone_count == 3 and zones.total_area == 48 and not zones.warnings
    schedule = compare_takeoff(path, path, unit="mm")
    area = next(row for row in schedule.rows if row.category.value == "area")
    assert area.before == area.after == 32 and area.status == "unchanged"


def test_summary_stage_consumes_ambiguous_zone_output(capsys):
    from cad_dxf_agent.llm.stage_handlers.detect_zones_handler import DetectZonesHandler
    from cad_dxf_agent.llm.stage_handlers.summarize_handler import SummarizeHandler

    ctx = {"drawing_context": load_dxf(SOURCED / "jscad-polylines.dxf")}
    result = DetectZonesHandler().execute(None, ctx, "")
    summary = SummarizeHandler().execute(None, {**ctx, **result}, "")
    assert summary["total_area"] is None
    assert summary["zone_warnings"] == result["zone_warnings"]
    assert "Review the floor-area total" in summary["plain_description"]
    assert main(["takeoff", str(SOURCED / "jscad-polylines.dxf"), "--csv"]) == 0
    assert "overlap" in capsys.readouterr().err
