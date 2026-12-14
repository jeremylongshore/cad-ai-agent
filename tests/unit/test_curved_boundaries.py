"""Physical and replay controls for enclosures drawn from independent circular arcs."""

import math

import ezdxf
import pytest

from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.core.takeoff_comparison import compare_takeoff
from cad_dxf_agent.core.zone_detector import detect_zones


def _save(doc, path):
    doc.saveas(path)
    return path


def _semicircle(model, *, radius=10, x=25, z=5, mirrored=False):
    # Extrusion -Z reflects local X. The world arc has the same upper semicircle.
    sign = -1 if mirrored else 1
    arc = model.add_arc(
        (sign * x, 0, sign * z), radius, 0, 180, dxfattribs={"extrusion": (0, 0, sign)}
    )
    line = model.add_line((x + radius, 0, z), (x - radius, 0, z))
    return {e.dxf.handle for e in (arc, line)}


@pytest.mark.parametrize("mirrored", [False, True])
def test_native_semicircle_matches_metric_bulge_and_replays_old_zero(tmp_path, mirrored):
    issued = ezdxf.new(units=ezdxf.units.IN)
    handles = _semicircle(issued.modelspace(), x=1e6, mirrored=mirrored)
    before = _save(issued, tmp_path / "issued.dxf")
    revised = ezdxf.new(units=ezdxf.units.MM)
    revised.modelspace().add_lwpolyline(
        [((1e6 + 10) * 25.4, 0, 1), ((1e6 - 10) * 25.4, 0, 0)],
        format="xyb",
        close=True,
        dxfattribs={"elevation": 127},
    )
    after = _save(revised, tmp_path / "revised.dxf")
    native = detect_zones(load_dxf(before))
    (zone,) = native.zones
    assert native.total_area == pytest.approx(50 * math.pi, abs=1e-8)
    assert zone.perimeter == pytest.approx(20 + 10 * math.pi, abs=1e-8)
    assert set(zone.source_handles) == handles and zone.centroid.z == 5
    schedule = compare_takeoff(before, after, unit="in")
    (area,) = [r for r in schedule.rows if r.category == "area"]
    assert schedule.version == 19
    assert (area.scope, area.before, area.after, area.delta) == (
        "Enclosed area at elevation 5 in",
        157.08,
        157.08,
        0,
    )
    archived = compare_takeoff(before, after, unit="in", version=17)
    (old,) = [r for r in archived.rows if r.category == "area"]
    assert (old.scope, old.before, old.after) == ("Room area at elevation 5 in", 0, 157.08)


@pytest.mark.parametrize("defect", ["gap", "offset", "branch", "nested"])
def test_uncertain_mixed_ring_withholds_area_and_preserves_linear_takeoff(tmp_path, defect):
    doc = ezdxf.new(units=ezdxf.units.MM)
    model = doc.modelspace()
    model.add_arc((0, 0), 10, 0, 180)
    model.add_line(
        (-10, 0.01 if defect == "offset" else 0), (10, 0.01 if defect in {"gap", "offset"} else 0)
    )
    if defect == "branch":
        model.add_line((-10, 0), (-20, 0))
    if defect == "nested":
        _semicircle(model, radius=1, x=0, z=0)
    file = _save(doc, tmp_path / "mixed.dxf")
    result = compare_takeoff(file, file, unit="mm")
    (area,) = [r for r in result.rows if r.category == "area"]
    assert (area.before, area.after, area.delta, area.status) == (None, None, None, "review")
    assert result.before.room_warnings
    if defect != "nested":
        assert {e.handle for e in result.before.unresolved_boundaries} == {
            e.dxf.handle for e in model
        }
    assert next(r for r in result.rows if r.category == "linear").delta == 0


def test_arcs_are_separate_by_world_elevation_layout_and_plane(tmp_path):
    doc = ezdxf.new(units=ezdxf.units.MM)
    model = doc.modelspace()
    handles = _semicircle(model)
    model.add_arc((25, 0, 3), 10, 0, 180)
    model.add_arc((25, 0, 5), 10, 0, 180, dxfattribs={"extrusion": (0, 1, 0)})
    doc.layout().add_line((35, 0, 3), (15, 0, 3))
    result = detect_zones(load_dxf(_save(doc, tmp_path / "planes.dxf")))
    (zone,) = result.zones
    assert set(zone.source_handles) == handles and not result.warnings
    assert result.total_area == pytest.approx(50 * math.pi)


def test_arc_only_contour_and_native_circle_cannot_issue_a_false_area_loss(tmp_path):
    issued = ezdxf.new(units=ezdxf.units.MM)
    for start in (0, 180):
        issued.modelspace().add_arc((0, 0), 10, start, start + 180)
    revised = ezdxf.new(units=ezdxf.units.MM)
    revised.modelspace().add_circle((0, 0), 10)
    schedule = compare_takeoff(
        _save(issued, tmp_path / "arcs.dxf"), _save(revised, tmp_path / "circle.dxf"), unit="mm"
    )
    (area,) = [r for r in schedule.rows if r.category == "area"]
    assert area.status == "review" and area.delta is None
    assert "Arc-only contour" in schedule.before.room_warnings[0]


def test_separate_open_arc_chain_does_not_hide_other_enclosed_areas(tmp_path):
    doc = ezdxf.new(units=ezdxf.units.MM)
    model = doc.modelspace()
    model.add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True)
    model.add_arc((30, -20), 7, 0, 150)
    model.add_arc((45, -20), 8, 0, 180)
    zones = detect_zones(load_dxf(_save(doc, tmp_path / "unrelated.dxf")))
    assert not zones.warnings and zones.total_area == 100
