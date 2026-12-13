from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.core.takeoff_comparison import compare_takeoff
from cad_dxf_agent.core.takeoff_engine import generate_takeoff
from cad_dxf_agent.core.takeoff_review import schedule_digest
from cad_dxf_agent.core.zone_detector import detect_zones

SEEDS = Path(__file__).parents[1] / "fixtures/revision/invalid_room"


def test_invalid_revision_withholds_area_and_replays_original_schedule():
    paths = (SEEDS / "issued.dxf", SEEDS / "revised.dxf")
    area, linear = compare_takeoff(*paths, unit="ft").rows
    assert (area.before, area.after, area.delta, area.status) == (100, None, None, "review")
    assert area.after_items == []
    assert (linear.before, linear.after, linear.delta) == (40, 48.28, 8.28)
    # Captured from the production v10 CLI before boundary validation was introduced.
    assert schedule_digest(compare_takeoff(*paths, unit="ft", version=10)) == (
        "e4f7da2d8305b9765feba708ac60a257d5e88e97d9cef8effbb03c9fa351ba18"
    )


@pytest.mark.parametrize("classic", [False, True])
@pytest.mark.parametrize(
    "vertices,closed,reason",
    [
        ([(0, 0), (10, 10), (0, 10), (10, 0)], True, "Self-intersecting outline"),
        ([(0, 0), (10, 8), (0, 10), (14, 0), (0, 0)], False, "Self-intersecting outline"),
        ([(0, 0), (5, 0), (10, 0)], True, "Degenerate outline"),
    ],
)
def test_bad_outline_retains_plane_and_source_while_other_rooms_remain_measurable(
    tmp_path, classic, vertices, closed, reason
):
    doc = ezdxf.new(units=ezdxf.units.FT)
    model = doc.modelspace()
    doc.layers.new("WALLS")
    attrs = {"layer": "WALLS", "extrusion": (0, 0, -1)}
    if classic:
        bad = model.add_polyline2d(
            vertices, close=closed, dxfattribs={**attrs, "elevation": (0, 0, 7)}
        )
    else:
        bad = model.add_lwpolyline(vertices, close=closed, dxfattribs={**attrs, "elevation": 7})
    good = model.add_lwpolyline(
        [(30, 0), (40, 0), (40, 10), (30, 10)], close=True, dxfattribs={"layer": "WALLS"}
    )
    model.add_lwpolyline([(1, 0), (1.01, 0)], dxfattribs={"layer": "WALLS"})
    model.add_lwpolyline(
        vertices, close=True, dxfattribs={"layer": "WALLS", "extrusion": (1, 0, 0)}
    )
    doc.layout().add_lwpolyline(vertices, close=True, dxfattribs={"layer": "WALLS"})
    path = tmp_path / "rooms.dxf"
    doc.saveas(path)
    context = load_dxf(path)
    result = detect_zones(context, layout="Model")
    assert result.zone_count == 1 and result.total_area is None
    assert result.zones[0].area == 100 and result.zones[0].source_handles == [good.dxf.handle]
    (boundary,) = result.unresolved_boundaries
    assert boundary.model_dump() == {
        "handle": bad.dxf.handle,
        "entity_type": bad.dxftype(),
        "layout": "Model",
        "elevation": -7,
        "reason": reason,
    }
    assert bad.dxf.handle in result.warnings[0]
    assert {b.layout for b in detect_zones(context).unresolved_boundaries} == {"Model", "Layout1"}
    report = generate_takeoff(context, unit="ft")
    assert [i.quantity for i in report.items if i.category.value == "area"] == [100]
    assert report.warnings


@pytest.mark.parametrize("classic", [False, True])
def test_collapsed_closed_outline_can_be_reviewed_at_its_world_location(tmp_path, classic):
    from cad_dxf_agent.core.takeoff_highlights import render_row_previews
    from cad_dxf_agent.core.takeoff_review import QuantityReview

    doc = ezdxf.new(units=ezdxf.units.FT)
    attrs = {"extrusion": (0, 0, -1)}
    if classic:
        entity = doc.modelspace().add_polyline2d(
            [(3, 4)], close=True, dxfattribs={**attrs, "elevation": (0, 0, 7)}
        )
    else:
        entity = doc.modelspace().add_lwpolyline(
            [(3, 4)], close=True, dxfattribs={**attrs, "elevation": 7}
        )
    path = tmp_path / "collapsed.dxf"
    doc.saveas(path)
    first = SEEDS / "issued.dxf"
    schedule = compare_takeoff(first, path, unit="ft")
    area = next(r for r in schedule.rows if r.category.value == "area")
    assert area.after is None and area.status == "review"
    review = QuantityReview(schedule=schedule, schedule_sha256=schedule_digest(schedule))
    _, revised = render_row_previews(review, area, first, path)
    assert revised.handles == [entity.dxf.handle]
    assert "X [-3, -3]   Y [4, 4]   Z [-7, -7]" in revised.location
