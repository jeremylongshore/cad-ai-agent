import ezdxf
import pytest
from shapely.geometry import Point, Polygon

from cad_dxf_agent.core.block_quantities import PlacementRegion
from cad_dxf_agent.core.design_ops import TakeoffGenerator
from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.core.primitive_extractors import extract_symbols
from cad_dxf_agent.core.region_context import RegionContextBuilder
from cad_dxf_agent.core.takeoff_engine import generate_takeoff
from cad_dxf_agent.models.cad_schema import Point2D
from cad_dxf_agent.models.region_schema import BoundingBox, NormalizedRegion, RegionType


def region(bounds, **kwargs):
    box = BoundingBox(min_x=bounds[0], min_y=bounds[1], max_x=bounds[2], max_y=bounds[3])
    return NormalizedRegion(
        bounds=box,
        center=box.center,
        source_type=kwargs.pop("source_type", RegionType.BOX_SELECT),
        **kwargs,
    )


def grid_drawing(tmp_path, **props):
    doc = ezdxf.new()
    doc.units = 2
    doc.blocks.new("LIGHT").add_circle((0, 0), 0.25)
    ref = doc.modelspace().add_blockref(
        "LIGHT",
        (8, 20, 5),
        dxfattribs={
            "column_count": 3,
            "column_spacing": 10,
            "row_count": 2,
            "row_spacing": 6,
            **props,
        },
    )
    file = tmp_path / "lights.dxf"
    doc.saveas(file)
    return load_dxf(file), ref


def test_whole_and_partial_array_counts_keep_native_evidence(tmp_path):
    context, ref = grid_drawing(tmp_path)
    assert context.entity_count == 1
    assert extract_symbols(context).counts_by_block == {"LIGHT": 6}
    assert extract_symbols(context).counts_by_layer == {"0": 6}
    (signed,) = generate_takeoff(context, unit="ft").items
    (candidate,) = TakeoffGenerator().generate(context, "estimate the light quantity").items
    assert signed.quantity == candidate.quantity == 6
    assert signed.entity_handles == candidate.entity_handles == [ref.dxf.handle]
    selection = RegionContextBuilder(margin=0).build(context, region((27, 19, 29, 27)))
    assert not selection.entities  # base insertion point is outside the associator's query
    result = TakeoffGenerator().generate(context, "count lights", selection)
    assert result.total_quantity_items == 2
    assert result.items[0].entity_handles == [ref.dxf.handle]


@pytest.mark.parametrize("extrusion", [(0, 0, 1), (0, 1, 0), (1, 2, 3)])
def test_rotated_tilted_array_against_native_positions(tmp_path, extrusion):
    context, ref = grid_drawing(
        tmp_path,
        extrusion=extrusion,
        rotation=31,
        xscale=-2,
        column_count=7,
        row_count=8,
        row_spacing=-3,
    )
    positions = [e.ocs().to_wcs(e.dxf.insert) for e in ref.multi_insert()]
    p = positions[17]
    polygon = [
        (p.x - 12, p.y - 15),
        (p.x + 15, p.y - 15),
        (p.x + 15, p.y + 12),
        (p.x + 3, p.y + 12),
        (p.x + 3, p.y - 7),
        (p.x - 12, p.y + 12),
    ]
    cases = [
        (
            region((p.x - 8, p.y - 9, p.x + 8, p.y + 9)),
            lambda q: abs(q.x - p.x) <= 8 and abs(q.y - p.y) <= 9,
        ),
        (
            region(
                (p.x - 13, p.y - 13, p.x + 13, p.y + 13),
                source_type=RegionType.CIRCLE_SELECT,
                radius=13,
            ),
            lambda q: (q.x - p.x) ** 2 + (q.y - p.y) ** 2 <= 169,
        ),
        (
            region(
                (p.x - 12, p.y - 15, p.x + 15, p.y + 12),
                source_type=RegionType.FREEHAND_LOOP,
                polygon=[Point2D(x=x, y=y) for x, y in polygon],
            ),
            lambda q: Polygon(polygon).covers(Point(q.x, q.y)),
        ),
    ]
    for area, inside in cases:
        expected = sum(inside(q) for q in positions)
        assert 0 < expected < len(positions)
        assert PlacementRegion(area.bounds, area).count(context.entities[0]) == expected


def test_coincident_rows_and_large_grid_use_one_handle(tmp_path):
    context, ref = grid_drawing(tmp_path, row_count=100, row_spacing=0)
    assert extract_symbols(context).total_inserts == len(list(ref.multi_insert())) == 3
    area = region((17, 19, 29, 21))
    assert PlacementRegion(area.bounds, area).count(context.entities[0]) == 2
    context, _ = grid_drawing(
        tmp_path, row_count=30000, column_count=30000, row_spacing=1, column_spacing=1
    )
    area = region((8, 20, 30008, 30020))
    assert PlacementRegion(area.bounds, area).count(context.entities[0]) == 900_000_000


def test_missing_legacy_geometry_abstains_for_region_but_counts_whole_array(tmp_path):
    context, _ = grid_drawing(tmp_path)
    context.entities[0].attributes.pop("insert_grid")
    area = RegionContextBuilder().build(context, region((7, 19, 29, 27)))
    scoped = TakeoffGenerator().generate(context, "count lights", area)
    assert scoped.total_quantity_items is None
    assert "unlocated_block_placements" in scoped.ambiguity_flags
    assert TakeoffGenerator().generate(context, "count lights").total_quantity_items == 6


def test_right_angle_array_on_selection_edge(tmp_path):
    context, _ = grid_drawing(tmp_path, rotation=90, column_spacing=100, row_spacing=4)
    edge = region((0, 20, 8, 220))
    assert PlacementRegion(edge.bounds, edge).count(context.entities[0]) == 6
