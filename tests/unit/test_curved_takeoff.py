import json
import math

import ezdxf
import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.core.entity_geometry import to_shapely


def drawing(tmp_path, vertices, *, closed):
    path = tmp_path / "curved.dxf"
    doc = ezdxf.new()
    doc.units = ezdxf.units.IN
    doc.modelspace().add_lwpolyline(
        vertices, format="xyb", close=closed, dxfattribs={"elevation": 8}
    )
    doc.saveas(path)
    return path


def report(capsys, *args):
    assert main(list(map(str, args)) + ["--json"]) == 0
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("bulge", [1.0, -1.0])
def test_circular_room_uses_native_arcs_in_both_windings(tmp_path, capsys, bulge):
    path = drawing(tmp_path, [(-12, 0, bulge), (12, 0, bulge)], closed=True)
    original = path.read_bytes()
    (zone,) = report(capsys, "zones", path)["zones"]
    assert zone["area"] == pytest.approx(144 * math.pi)
    assert zone["perimeter"] == pytest.approx(24 * math.pi)
    assert zone["centroid"]["x"] == pytest.approx(0, abs=1e-10)
    assert zone["centroid"]["y"] == pytest.approx(0, abs=1e-10)
    assert min(p["y"] for p in zone["boundary"]) == pytest.approx(-12, abs=0.01)
    quantities = report(capsys, "takeoff", path, "--unit", "ft")["items"]
    assert [(i["category"], i["quantity"], i["unit"]) for i in quantities] == [
        ("linear", round(2 * math.pi, 2), "ft"),
        ("area", round(math.pi, 2), "sq_ft"),
    ]
    assert [p.z for p in load_dxf(path).entities[0].geometry.points] == [8, 8]
    polygon = to_shapely(load_dxf(path).entities[0])
    assert polygon.is_valid and polygon.area == pytest.approx(zone["area"], rel=0.0003)
    assert path.read_bytes() == original


@pytest.mark.parametrize("bulge", [1, -1, 2, -2, 1e-8])
def test_open_arc_has_no_closing_bulge(tmp_path, capsys, bulge):
    path = drawing(tmp_path, [(0, 0, bulge), (24, 0, 900)], closed=False)
    theta = 4 * math.atan(abs(bulge))
    expected = 24 * theta / (2 * math.sin(theta / 2))
    (linear,) = report(capsys, "takeoff", path, "--unit", "in")["items"]
    assert linear["quantity"] == round(expected, 2)
    assert report(capsys, "zones", path)["zone_count"] == 0


@pytest.mark.parametrize("bulge", [1, -1])
def test_signed_segment_area_for_convex_and_concave_room(tmp_path, capsys, bulge):
    pts = [(1e6, 1e6, bulge), (1e6 + 12, 1e6, 0), (1e6 + 12, 1e6 + 12, 0), (1e6, 1e6 + 12, 0)]
    path = drawing(tmp_path, pts, closed=True)
    (zone,) = report(capsys, "zones", path)["zones"]
    assert zone["area"] == pytest.approx(144 + bulge * math.pi * 18)
    assert zone["perimeter"] == pytest.approx(36 + 6 * math.pi)


def test_inferred_closure_ignores_unused_final_bulge(tmp_path, capsys):
    path = drawing(tmp_path, [(-12, 0, 1), (12, 0, 0), (-12, 0, 900)], closed=False)
    (room,) = report(capsys, "zones", path)["zones"]
    assert room["area"] == pytest.approx(72 * math.pi)
    assert room["perimeter"] == pytest.approx(24 + 12 * math.pi)


def test_two_vertices_with_only_the_closing_segment_curved(tmp_path, capsys):
    path = drawing(tmp_path, [(-12, 0, 0), (12, 0, 2)], closed=True)
    (room,) = report(capsys, "zones", path)["zones"]
    radius = 15
    sweep = 4 * math.atan(2)
    assert room["area"] == pytest.approx(radius**2 / 2 * (sweep - math.sin(sweep)))
    assert room["perimeter"] == pytest.approx(24 + radius * sweep)


def test_single_vertex_with_bulge_preserves_point_geometry(tmp_path, capsys):
    path = drawing(tmp_path, [(1, 2, 1)], closed=True)
    entity = load_dxf(path).entities[0]
    assert to_shapely(entity).geom_type == "Point"
    assert report(capsys, "zones", path)["zone_count"] == 0


def test_native_arcs_and_circles_include_only_measured_model_handles(tmp_path, capsys):
    path = tmp_path / "round.dxf"
    doc = ezdxf.new(units=ezdxf.units.IN)
    model = doc.modelspace()
    doc.layers.add("PIPE")
    layer = {"layer": "PIPE"}
    entities = [
        model.add_arc((10, 0), 12, 350, 10, dxfattribs=layer),
        model.add_arc((30, 0), 12, 45, 405, dxfattribs=layer),
        model.add_circle((60, 0), 12, dxfattribs={**layer, "extrusion": (0, 1, 0)}),
        model.add_arc((85, 0), 12, 85, 25, dxfattribs=layer),
    ]
    model.add_arc((100, 0), 1000, 45, 45, dxfattribs=layer)
    doc.layout().add_circle((0, 0), 1200, dxfattribs=layer)
    doc.saveas(path)
    original = path.read_bytes()
    result = report(capsys, "takeoff", path, "--unit", "ft")
    (linear,) = [item for item in result["items"] if item["category"] == "linear"]
    assert linear["quantity"] == round(math.radians(20 + 360 + 360 + 300), 2)
    assert linear["source_layer"] == "PIPE" and linear["unit"] == "ft"
    assert linear["entity_handles"] == [e.dxf.handle for e in entities]
    assert result["zone_count"] == 0 and path.read_bytes() == original
