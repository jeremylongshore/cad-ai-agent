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


def test_elliptical_rail_comparison_replays_current_and_historical_schedules(tmp_path, capsys):
    from cad_dxf_agent.core.takeoff_comparison import compare_takeoff
    from cad_dxf_agent.core.takeoff_engine import generate_takeoff

    paths = [tmp_path / "issued.dxf", tmp_path / "revised.dxf"]
    handles = []
    for path, size, unit, stop in zip(
        paths, (12, 1), (ezdxf.units.IN, ezdxf.units.FT), (math.tau, math.pi), strict=True
    ):
        doc = ezdxf.new(units=unit)
        doc.layers.add("RAIL")
        rail = doc.modelspace().add_ellipse(
            (40, 20, 16),
            major_axis=(3 * size, 0, 4 * size),
            ratio=0.5,
            end_param=stop,
            dxfattribs={"layer": "RAIL", "extrusion": (0, 1, 0)},
        )
        doc.layout().add_ellipse((0, 0), major_axis=(1000, 0), ratio=0.6)
        handles.append(rail.dxf.handle)
        doc.saveas(path)

    sources = [p.read_bytes() for p in paths]
    (line,) = report(capsys, "takeoff", paths[1], "--unit", "ft")["items"]
    assert (line["quantity"], line["unit"], line["entity_handles"]) == (12.11, "ft", [handles[1]])
    current = compare_takeoff(*paths, unit="ft")
    (row,) = current.rows
    assert (row.before, row.after, row.delta, row.status) == (24.22, 12.11, -12.11, "changed")
    assert current.before.excluded_paper_entities == current.after.excluded_paper_entities == 1
    assert row.before_items[0].entity_handles == [handles[0]]
    assert row.after_items[0].entity_handles == [handles[1]]
    for version in (1, 2, 3, 4, 5, 6, 7):
        schedule = compare_takeoff(*paths, unit="ft", version=version)
        if version < 6:
            assert not schedule.rows
            assert schedule.before.unmeasured_model_entities == {"ELLIPSE": 1}
        else:
            assert schedule.rows == current.rows and schedule.before.unmeasured_model_entities == {}
        saved = tmp_path / f"schedule-{version}.json"
        saved.write_text(schedule.model_dump_json())
        assert (
            main(
                [
                    "review-takeoff",
                    str(saved),
                    "--verify",
                    "--before",
                    str(paths[0]),
                    "--after",
                    str(paths[1]),
                ]
            )
            == 0
        )
        assert f"measurement version {version}" in capsys.readouterr().err
    assert [p.read_bytes() for p in paths] == sources

    cached = load_dxf(paths[1])
    for entity in cached.entities:
        entity.attributes.pop("start_param")
        entity.attributes.pop("end_param")
    (incomplete,) = generate_takeoff(cached, unit="ft").items
    assert incomplete.quantity is None
    assert incomplete.measured_items == []
    assert [path.handle for path in incomplete.unmeasured_paths] == [handles[1]]


@pytest.mark.parametrize(
    ("ratio", "start", "end"),
    [
        (0.5, 5.8, 0.7),
        (0.1, 0.25, 2.8),
        (0.000001, 0, math.tau),
        (1, 0.6, 4.2),
        (0.4, 0.5, 0.5),
    ],
)
def test_ellipse_sweep_matches_independent_chord_sum(ratio, start, end):
    from itertools import pairwise

    from cad_dxf_agent.core.ellipse_geometry import ellipse_length

    # Independent geometric reference from sampled points on a 5:5*ratio ellipse.
    span = end - start if end >= start else math.tau - start + end
    params = (start + i * span / 16384 for i in range(16385))
    points = ((5 * math.cos(t), 5 * ratio * math.sin(t)) for t in params)
    reference = math.fsum(math.dist(p, q) for p, q in pairwise(points))
    assert ellipse_length((3, 0, 4), ratio, start, end) == pytest.approx(reference, rel=2e-8)
