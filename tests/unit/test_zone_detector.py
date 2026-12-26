"""Tests for the zone detector — closed-loop detection and area calculation."""

from __future__ import annotations

from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.core.zone_detector import (
    _aspect_ratio,
    _polygon_centroid,
    _polygon_perimeter,
    _shoelace_area,
    detect_zones,
)
from cad_dxf_agent.models.cad_schema import DrawingContext, Point2D

# ---------------------------------------------------------------------------
# DXF builder helpers
# ---------------------------------------------------------------------------


def _make_drawing_with_closed_polyline(tmp_path: Path, *, layer: str = "WALL") -> DrawingContext:
    """Create a drawing with a single closed LWPOLYLINE (10x10 square)."""
    doc = ezdxf.new(dxfversion="R2018")
    doc.units = ezdxf.units.FT
    msp = doc.modelspace()
    doc.layers.add(layer, color=1)
    msp.add_lwpolyline(
        [(0, 0), (10, 0), (10, 10), (0, 10)],
        close=True,
        dxfattribs={"layer": layer},
    )
    path = tmp_path / "closed_poly.dxf"
    doc.saveas(str(path))
    return load_dxf(path)


def _make_drawing_with_open_polyline(tmp_path: Path) -> DrawingContext:
    """Create a drawing with an open LWPOLYLINE (not closed)."""
    doc = ezdxf.new(dxfversion="R2018")
    msp = doc.modelspace()
    doc.layers.add("WALL", color=1)
    msp.add_lwpolyline(
        [(0, 0), (10, 0), (10, 10)],
        close=False,
        dxfattribs={"layer": "WALL"},
    )
    path = tmp_path / "open_poly.dxf"
    doc.saveas(str(path))
    return load_dxf(path)


def _make_drawing_with_multiple_polylines(tmp_path: Path) -> DrawingContext:
    """Create a drawing with two closed polylines (rooms)."""
    doc = ezdxf.new(dxfversion="R2018")
    msp = doc.modelspace()
    doc.layers.add("WALL", color=1)
    # Room 1: 10x10 = area 100
    msp.add_lwpolyline(
        [(0, 0), (10, 0), (10, 10), (0, 10)],
        close=True,
        dxfattribs={"layer": "WALL"},
    )
    # Room 2: 20x15 = area 300
    msp.add_lwpolyline(
        [(20, 0), (40, 0), (40, 15), (20, 15)],
        close=True,
        dxfattribs={"layer": "WALL"},
    )
    path = tmp_path / "multi_poly.dxf"
    doc.saveas(str(path))
    return load_dxf(path)


def _make_drawing_with_lines_rectangle(tmp_path: Path) -> DrawingContext:
    """Create a drawing with 4 LINE segments forming a rectangle."""
    doc = ezdxf.new(dxfversion="R2018")
    msp = doc.modelspace()
    doc.layers.add("WALL", color=1)
    # 20x10 rectangle from 4 lines
    msp.add_line((0, 0), (20, 0), dxfattribs={"layer": "WALL"})
    msp.add_line((20, 0), (20, 10), dxfattribs={"layer": "WALL"})
    msp.add_line((20, 10), (0, 10), dxfattribs={"layer": "WALL"})
    msp.add_line((0, 10), (0, 0), dxfattribs={"layer": "WALL"})
    path = tmp_path / "line_rect.dxf"
    doc.saveas(str(path))
    return load_dxf(path)


def _make_drawing_with_text_labels(tmp_path: Path) -> DrawingContext:
    """Create a drawing with a closed polyline and a nearby text label."""
    doc = ezdxf.new(dxfversion="R2018")
    msp = doc.modelspace()
    doc.layers.add("WALL", color=1)
    doc.layers.add("TEXT", color=3)
    # 15x15 room
    msp.add_lwpolyline(
        [(0, 0), (15, 0), (15, 15), (0, 15)],
        close=True,
        dxfattribs={"layer": "WALL"},
    )
    # Label near centroid
    msp.add_text(
        "KITCHEN",
        dxfattribs={"layer": "TEXT", "height": 2.0, "insert": (7, 7)},
    )
    path = tmp_path / "labeled.dxf"
    doc.saveas(str(path))
    return load_dxf(path)


def _make_drawing_mixed(tmp_path: Path) -> DrawingContext:
    """Drawing with one closed + one open polyline."""
    doc = ezdxf.new(dxfversion="R2018")
    msp = doc.modelspace()
    doc.layers.add("WALL", color=1)
    # Closed
    msp.add_lwpolyline(
        [(0, 0), (10, 0), (10, 10), (0, 10)],
        close=True,
        dxfattribs={"layer": "WALL"},
    )
    # Open
    msp.add_lwpolyline(
        [(20, 0), (30, 0), (30, 10)],
        close=False,
        dxfattribs={"layer": "WALL"},
    )
    path = tmp_path / "mixed.dxf"
    doc.saveas(str(path))
    return load_dxf(path)


def _make_drawing_annotation_only(tmp_path: Path) -> DrawingContext:
    """Drawing with polylines only on annotation layers (should be filtered)."""
    doc = ezdxf.new(dxfversion="R2018")
    msp = doc.modelspace()
    doc.layers.add("WALL", color=1)
    doc.layers.add("NOTES", color=3)
    # Closed polyline on annotation layer
    msp.add_lwpolyline(
        [(0, 0), (10, 0), (10, 10), (0, 10)],
        close=True,
        dxfattribs={"layer": "NOTES"},
    )
    # A wall line to make WALL layer non-empty for classification
    msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "WALL"})
    path = tmp_path / "annotation_only.dxf"
    doc.saveas(str(path))
    return load_dxf(path)


def _make_hallway_drawing(tmp_path: Path) -> DrawingContext:
    """Drawing with a long narrow closed polyline (hallway)."""
    doc = ezdxf.new(dxfversion="R2018")
    msp = doc.modelspace()
    doc.layers.add("WALL", color=1)
    # 50x5 → aspect ratio 10:1
    msp.add_lwpolyline(
        [(0, 0), (50, 0), (50, 5), (0, 5)],
        close=True,
        dxfattribs={"layer": "WALL"},
    )
    path = tmp_path / "hallway.dxf"
    doc.saveas(str(path))
    return load_dxf(path)


# ---------------------------------------------------------------------------
# Closed polyline detection tests
# ---------------------------------------------------------------------------


class TestClosedPolylineDetection:
    """Tests for detecting zones from closed LWPOLYLINE entities."""

    def test_single_closed_polyline(self, tmp_path):
        ctx = _make_drawing_with_closed_polyline(tmp_path)
        result = detect_zones(ctx)
        assert result.zone_count == 1
        assert result.zones[0].area == pytest.approx(100.0)

    def test_multiple_closed_polylines(self, tmp_path):
        ctx = _make_drawing_with_multiple_polylines(tmp_path)
        result = detect_zones(ctx)
        assert result.zone_count == 2
        areas = sorted(z.area for z in result.zones)
        assert areas[0] == pytest.approx(100.0)
        assert areas[1] == pytest.approx(300.0)
        assert result.total_area == pytest.approx(400.0)

    def test_open_polyline_not_detected(self, tmp_path):
        ctx = _make_drawing_with_open_polyline(tmp_path)
        result = detect_zones(ctx)
        assert result.zone_count == 0

    def test_mixed_closed_and_open(self, tmp_path):
        ctx = _make_drawing_mixed(tmp_path)
        result = detect_zones(ctx)
        assert result.zone_count == 1
        assert result.zones[0].area == pytest.approx(100.0)

    def test_layer_filtering(self, tmp_path):
        """Polylines on annotation layers should be filtered out."""
        ctx = _make_drawing_annotation_only(tmp_path)
        result = detect_zones(ctx)
        assert result.zone_count == 0


class TestLineSegmentCycles:
    """Tests for detecting zones from connected LINE segments."""

    def test_rectangle_from_lines(self, tmp_path):
        ctx = _make_drawing_with_lines_rectangle(tmp_path)
        result = detect_zones(ctx)
        assert result.zone_count >= 1
        # At least one zone should have the expected area (20x10 = 200)
        areas = [z.area for z in result.zones]
        assert any(pytest.approx(200.0, rel=0.01) == a for a in areas)

    @pytest.mark.parametrize("rooms", [2, 260])
    def test_shared_walls_count_each_room_once(self, tmp_path, rooms):
        doc = ezdxf.new()
        walls = doc.modelspace()
        rails = {walls.add_line((0, y), (10 * rooms, y)).dxf.handle for y in (0, 10)}
        dividers = [walls.add_line((10 * i, 0), (10 * i, 10)).dxf.handle for i in range(rooms + 1)]
        walls.add_line((0, 0), (-10, -10))
        path = tmp_path / "rooms.dxf"
        doc.saveas(path)
        ctx = load_dxf(path)
        result = detect_zones(ctx)
        assert result.zone_count == rooms
        assert result.total_area == pytest.approx(rooms * 100)
        for i, zone in enumerate(sorted(result.zones, key=lambda z: z.centroid.x)):
            assert zone.area == pytest.approx(100)
            assert zone.perimeter == pytest.approx(40)
            assert set(zone.source_handles) == rails | set(dividers[i : i + 2])
        assert detect_zones(ctx) == result

    def test_nested_faces_and_layout_isolation(self, tmp_path):
        doc = ezdxf.new()
        doc.units = ezdxf.units.FT
        walls = doc.modelspace()
        for lo, hi in [(0, 20), (5, 15)]:
            corners = [(lo, lo), (hi, lo), (hi, hi), (lo, hi), (lo, lo)]
            for start, end in zip(corners[:-1], corners[1:], strict=True):
                walls.add_line(start, end)
        sheet = doc.layouts.new("Sheet A")
        sheet.add_line((0, 10), (20, 10))
        sheet.add_text("KITCHEN", dxfattribs={"insert": (10, 10)})
        path = tmp_path / "nested.dxf"
        doc.saveas(path)
        result = detect_zones(load_dxf(path))
        assert not result.warnings
        inner, outer = sorted(result.zones, key=lambda z: z.area)
        assert result.total_area == pytest.approx(400)
        assert (inner.area, outer.area, outer.perimeter) == (100, 300, 120)
        assert len(outer.holes) == 1
        assert len(outer.source_handles) == 8
        assert inner.space == outer.space == "Model"
        assert inner.inferred_type == "room"

    def test_dense_linework_warns_and_preserves_other_zones(self, tmp_path, monkeypatch):
        monkeypatch.setattr("cad_dxf_agent.core.zone_detector._MAX_WALL_CROSSINGS", 1)
        doc = ezdxf.new()
        walls = doc.modelspace()
        walls.add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True)
        for x in (2, 5):
            walls.add_line((x, -1), (x, 11))
        walls.add_line((0, 4), (10, 4))
        path = tmp_path / "dense.dxf"
        doc.saveas(path)
        result = detect_zones(load_dxf(path))
        assert result.zone_count == 1
        assert result.warnings and "Model" in result.warnings[0]
        assert result.total_area is None and result.total_area_unit is None
        assert result.zones[0].area == 100


# ---------------------------------------------------------------------------
# Area calculation tests
# ---------------------------------------------------------------------------


class TestAreaCalculation:
    """Tests for shoelace formula accuracy."""

    def test_unit_square(self):
        verts = [
            Point2D(x=0, y=0),
            Point2D(x=1, y=0),
            Point2D(x=1, y=1),
            Point2D(x=0, y=1),
        ]
        assert _shoelace_area(verts) == pytest.approx(1.0)

    def test_known_rectangle(self):
        verts = [
            Point2D(x=0, y=0),
            Point2D(x=20, y=0),
            Point2D(x=20, y=10),
            Point2D(x=0, y=10),
        ]
        assert _shoelace_area(verts) == pytest.approx(200.0)

    def test_triangle(self):
        verts = [
            Point2D(x=0, y=0),
            Point2D(x=10, y=0),
            Point2D(x=5, y=8),
        ]
        assert _shoelace_area(verts) == pytest.approx(40.0)

    def test_reversed_winding(self):
        """Shoelace should return positive area regardless of winding."""
        verts_cw = [
            Point2D(x=0, y=0),
            Point2D(x=0, y=10),
            Point2D(x=10, y=10),
            Point2D(x=10, y=0),
        ]
        verts_ccw = list(reversed(verts_cw))
        assert _shoelace_area(verts_cw) == pytest.approx(_shoelace_area(verts_ccw))

    def test_empty_vertices(self):
        assert _shoelace_area([]) == 0.0

    def test_two_vertices(self):
        assert _shoelace_area([Point2D(x=0, y=0), Point2D(x=1, y=1)]) == 0.0


class TestPerimeter:
    """Tests for polygon perimeter calculation."""

    def test_unit_square_perimeter(self):
        verts = [
            Point2D(x=0, y=0),
            Point2D(x=1, y=0),
            Point2D(x=1, y=1),
            Point2D(x=0, y=1),
        ]
        assert _polygon_perimeter(verts) == pytest.approx(4.0)

    def test_rectangle_perimeter(self):
        verts = [
            Point2D(x=0, y=0),
            Point2D(x=20, y=0),
            Point2D(x=20, y=10),
            Point2D(x=0, y=10),
        ]
        assert _polygon_perimeter(verts) == pytest.approx(60.0)


class TestCentroid:
    """Tests for polygon centroid calculation."""

    def test_square_centroid(self):
        verts = [
            Point2D(x=0, y=0),
            Point2D(x=10, y=0),
            Point2D(x=10, y=10),
            Point2D(x=0, y=10),
        ]
        c = _polygon_centroid(verts)
        assert c.x == pytest.approx(5.0)
        assert c.y == pytest.approx(5.0)

    def test_empty_centroid(self):
        c = _polygon_centroid([])
        assert c.x == 0.0
        assert c.y == 0.0


# ---------------------------------------------------------------------------
# Zone classification tests
# ---------------------------------------------------------------------------


class TestZoneClassification:
    """Tests for zone type inference."""

    def test_classification_by_nearby_text(self, tmp_path):
        ctx = _make_drawing_with_text_labels(tmp_path)
        result = detect_zones(ctx)
        assert result.zone_count == 1
        assert result.zones[0].inferred_type == "kitchen"

    def test_hallway_by_aspect_ratio(self, tmp_path):
        ctx = _make_hallway_drawing(tmp_path)
        result = detect_zones(ctx)
        assert result.zone_count == 1
        assert result.zones[0].inferred_type == "hallway"

    def test_closet_by_area(self, tmp_path):
        """Small area (< 20 sq units) → closet."""
        doc = ezdxf.new(dxfversion="R2018")
        doc.units = ezdxf.units.FT
        msp = doc.modelspace()
        doc.layers.add("WALL", color=1)
        # 4x4 = 16 sq units
        msp.add_lwpolyline(
            [(0, 0), (4, 0), (4, 4), (0, 4)],
            close=True,
            dxfattribs={"layer": "WALL"},
        )
        path = tmp_path / "closet.dxf"
        doc.saveas(str(path))
        ctx = load_dxf(path)
        result = detect_zones(ctx)
        assert result.zone_count == 1
        assert result.zones[0].inferred_type == "closet"

    def test_room_by_area(self, tmp_path):
        """Medium area (80-300 sq units) → room."""
        ctx = _make_drawing_with_closed_polyline(tmp_path)
        result = detect_zones(ctx)
        assert result.zone_count == 1
        # 10x10 = 100, classified as "room"
        assert result.zones[0].inferred_type == "room"

    def test_large_room_by_area(self, tmp_path):
        """Large area (300-600 sq units) → large_room."""
        doc = ezdxf.new(dxfversion="R2018")
        doc.units = ezdxf.units.FT
        msp = doc.modelspace()
        doc.layers.add("WALL", color=1)
        # 20x20 = 400 sq units
        msp.add_lwpolyline(
            [(0, 0), (20, 0), (20, 20), (0, 20)],
            close=True,
            dxfattribs={"layer": "WALL"},
        )
        path = tmp_path / "large_room.dxf"
        doc.saveas(str(path))
        ctx = load_dxf(path)
        result = detect_zones(ctx)
        assert result.zone_count == 1
        assert result.zones[0].inferred_type == "large_room"

    def test_open_area_by_area(self, tmp_path):
        """Very large area (> 600 sq units) → open_area."""
        doc = ezdxf.new(dxfversion="R2018")
        doc.units = ezdxf.units.FT
        msp = doc.modelspace()
        doc.layers.add("WALL", color=1)
        # 30x30 = 900 sq units
        msp.add_lwpolyline(
            [(0, 0), (30, 0), (30, 30), (0, 30)],
            close=True,
            dxfattribs={"layer": "WALL"},
        )
        path = tmp_path / "open_area.dxf"
        doc.saveas(str(path))
        ctx = load_dxf(path)
        result = detect_zones(ctx)
        assert result.zone_count == 1
        assert result.zones[0].inferred_type == "open_area"


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


class TestEdgeCases:
    """Edge cases and boundary conditions."""

    def test_empty_drawing(self):
        ctx = DrawingContext(file_path="empty.dxf")
        result = detect_zones(ctx)
        assert result.zone_count == 0
        assert result.confidence == 0.0
        assert result.total_area == 0.0

    def test_no_polylines_or_lines(self, tmp_path):
        """Drawing with only text entities → no zones."""
        doc = ezdxf.new(dxfversion="R2018")
        msp = doc.modelspace()
        doc.layers.add("TEXT", color=3)
        msp.add_text("Hello", dxfattribs={"layer": "TEXT", "height": 2.0, "insert": (0, 0)})
        path = tmp_path / "text_only.dxf"
        doc.saveas(str(path))
        ctx = load_dxf(path)
        result = detect_zones(ctx)
        assert result.zone_count == 0

    def test_tolerance_handling(self, tmp_path):
        """Near-miss closure within tolerance should be detected."""
        doc = ezdxf.new(dxfversion="R2018")
        msp = doc.modelspace()
        doc.layers.add("WALL", color=1)
        # Almost-closed polyline (last vertex 0.3 units from first)
        msp.add_lwpolyline(
            [(0, 0), (10, 0), (10, 10), (0, 10), (0.2, 0.2)],
            close=False,
            dxfattribs={"layer": "WALL"},
        )
        path = tmp_path / "near_close.dxf"
        doc.saveas(str(path))
        ctx = load_dxf(path)
        result = detect_zones(ctx, tolerance=0.5)
        assert result.zone_count == 1

    def test_tight_tolerance_rejects_near_miss(self, tmp_path):
        """With tight tolerance, near-miss should not be detected."""
        doc = ezdxf.new(dxfversion="R2018")
        msp = doc.modelspace()
        doc.layers.add("WALL", color=1)
        # Gap of 1.0 units
        msp.add_lwpolyline(
            [(0, 0), (10, 0), (10, 10), (0, 10), (0, 1)],
            close=False,
            dxfattribs={"layer": "WALL"},
        )
        path = tmp_path / "miss.dxf"
        doc.saveas(str(path))
        ctx = load_dxf(path)
        result = detect_zones(ctx, tolerance=0.1)
        assert result.zone_count == 0

    def test_confidence_scales_with_zone_count(self, tmp_path):
        ctx = _make_drawing_with_multiple_polylines(tmp_path)
        result = detect_zones(ctx)
        assert result.confidence == pytest.approx(0.4)  # 2 zones * 0.2

    def test_source_handles_populated(self, tmp_path):
        ctx = _make_drawing_with_closed_polyline(tmp_path)
        result = detect_zones(ctx)
        assert result.zone_count == 1
        assert len(result.zones[0].source_handles) == 1
        assert result.zones[0].source_handles[0]  # non-empty handle

    def test_perimeter_computed(self, tmp_path):
        ctx = _make_drawing_with_closed_polyline(tmp_path)
        result = detect_zones(ctx)
        assert result.zones[0].perimeter == pytest.approx(40.0)

    def test_centroid_inside_zone(self, tmp_path):
        ctx = _make_drawing_with_closed_polyline(tmp_path)
        result = detect_zones(ctx)
        c = result.zones[0].centroid
        assert c.x == pytest.approx(5.0)
        assert c.y == pytest.approx(5.0)


class TestAspectRatio:
    """Tests for the aspect ratio helper."""

    def test_square(self):
        verts = [
            Point2D(x=0, y=0),
            Point2D(x=10, y=0),
            Point2D(x=10, y=10),
            Point2D(x=0, y=10),
        ]
        assert _aspect_ratio(verts) == pytest.approx(1.0)

    def test_wide_rectangle(self):
        verts = [
            Point2D(x=0, y=0),
            Point2D(x=50, y=0),
            Point2D(x=50, y=5),
            Point2D(x=0, y=5),
        ]
        assert _aspect_ratio(verts) == pytest.approx(10.0)

    def test_single_point(self):
        assert _aspect_ratio([Point2D(x=0, y=0)]) == 1.0


# ---------------------------------------------------------------------------
# Geometry helper reference-value tests
# ---------------------------------------------------------------------------


class TestGeometryHelpers:
    """Reference-value assertions for geometry functions.

    These serve as regression tests with exact expected values,
    and as Shapely-equivalent reference tests for future migration.
    """

    def test_square_10x10_area(self):
        """10x10 square: area = 100.0"""
        points = [Point2D(x=0, y=0), Point2D(x=10, y=0), Point2D(x=10, y=10), Point2D(x=0, y=10)]
        assert _shoelace_area(points) == pytest.approx(100.0)

    def test_square_10x10_perimeter(self):
        """10x10 square: perimeter = 40.0"""
        points = [Point2D(x=0, y=0), Point2D(x=10, y=0), Point2D(x=10, y=10), Point2D(x=0, y=10)]
        assert _polygon_perimeter(points) == pytest.approx(40.0)

    def test_square_10x10_centroid(self):
        """10x10 square: centroid = (5.0, 5.0)"""
        points = [Point2D(x=0, y=0), Point2D(x=10, y=0), Point2D(x=10, y=10), Point2D(x=0, y=10)]
        c = _polygon_centroid(points)
        assert c.x == pytest.approx(5.0)
        assert c.y == pytest.approx(5.0)

    def test_square_10x10_aspect_ratio(self):
        """10x10 square: aspect_ratio = 1.0"""
        points = [Point2D(x=0, y=0), Point2D(x=10, y=0), Point2D(x=10, y=10), Point2D(x=0, y=10)]
        assert _aspect_ratio(points) == pytest.approx(1.0)

    def test_rectangle_10x5_aspect_ratio(self):
        """10x5 rectangle: aspect_ratio = 2.0"""
        points = [Point2D(x=0, y=0), Point2D(x=10, y=0), Point2D(x=10, y=5), Point2D(x=0, y=5)]
        assert _aspect_ratio(points) == pytest.approx(2.0)

    def test_rectangle_10x5_area(self):
        """10x5 rectangle: area = 50.0"""
        points = [Point2D(x=0, y=0), Point2D(x=10, y=0), Point2D(x=10, y=5), Point2D(x=0, y=5)]
        assert _shoelace_area(points) == pytest.approx(50.0)

    def test_rectangle_20x15_area(self):
        """20x15 rectangle: area = 300.0"""
        points = [Point2D(x=0, y=0), Point2D(x=20, y=0), Point2D(x=20, y=15), Point2D(x=0, y=15)]
        assert _shoelace_area(points) == pytest.approx(300.0)

    def test_degenerate_polygon_two_vertices(self):
        """Degenerate polygon (< 3 vertices): area = 0.0 without raising."""
        points = [Point2D(x=0, y=0), Point2D(x=10, y=0)]
        assert _shoelace_area(points) == pytest.approx(0.0)

    def test_degenerate_polygon_single_vertex(self):
        """Single vertex: area = 0.0 without raising."""
        points = [Point2D(x=5, y=5)]
        assert _shoelace_area(points) == pytest.approx(0.0)

    def test_degenerate_polygon_empty(self):
        """Empty polygon: area = 0.0 without raising."""
        points: list[Point2D] = []
        assert _shoelace_area(points) == pytest.approx(0.0)

    def test_triangle_area(self):
        """Right triangle (0,0)-(10,0)-(0,10): area = 50.0"""
        points = [Point2D(x=0, y=0), Point2D(x=10, y=0), Point2D(x=0, y=10)]
        assert _shoelace_area(points) == pytest.approx(50.0)

    def test_offset_rectangle_centroid(self):
        """Rectangle at (20,0)-(40,15): centroid = (30.0, 7.5)"""
        points = [Point2D(x=20, y=0), Point2D(x=40, y=0), Point2D(x=40, y=15), Point2D(x=20, y=15)]
        c = _polygon_centroid(points)
        assert c.x == pytest.approx(30.0)
        assert c.y == pytest.approx(7.5)


def test_projection_of_disconnected_levels_never_closes_a_floor(tmp_path):
    from cad_dxf_agent.core.takeoff_comparison import compare_takeoff

    path = tmp_path / "separate-walls.dxf"
    d = ezdxf.new(units=ezdxf.units.FT)
    points = [(0, 0), (5, 0), (5, 5), (0, 5)]
    for i, start in enumerate(points):
        z = 8 * (i % 2)
        d.modelspace().add_line((*start, z), (*points[(i + 1) % 4], z))
    # A sloping replacement for a missing horizontal edge still cannot close the room.
    d.modelspace().add_line((5, 0, 0), (5, 5, 8))
    d.saveas(path)
    assert detect_zones(load_dxf(path)).zone_count == 0
    assert all(r.category.value != "area" for r in compare_takeoff(path, path, unit="ft").rows)
    for version in (1, 2, 3, 4):
        old = compare_takeoff(path, path, unit="ft", version=version)
        assert [r.before for r in old.rows if r.category.value == "area"] == [25]


def test_stacked_floors_have_independent_topology_overlaps_and_labels(tmp_path):
    from cad_dxf_agent.core.takeoff_comparison import compare_takeoff

    path = tmp_path / "floors.dxf"
    d = ezdxf.new(units=ezdxf.units.FT)
    d.layers.add("WALLS")
    m = d.modelspace()
    points = [(0, 0), (5, 0), (5, 5), (0, 5)]
    lower = {
        m.add_line((*p, 0), (*points[(i + 1) % 4], 0), dxfattribs={"layer": "WALLS"}).dxf.handle
        for i, p in enumerate(points)
    }
    # Reversed OCS reflects X and Z into world space.
    upper = m.add_lwpolyline(
        [(-x, y) for x, y in points],
        close=True,
        dxfattribs={"layer": "WALLS", "extrusion": (0, 0, -1), "elevation": -8},
    )
    m.add_lwpolyline(points, close=True, dxfattribs={"layer": "WALLS", "extrusion": (0, 1, 0)})
    kitchen = m.add_text("KITCHEN", dxfattribs={"insert": (2, 2, 0)})
    office = m.add_text("OFFICE", dxfattribs={"insert": (-2, 2, -8), "extrusion": (0, 0, -1)})
    d.saveas(path)
    result = detect_zones(load_dxf(path))
    assert result.total_area == 50 and not result.warnings
    by_z = {z.centroid.z: z for z in result.zones}
    assert set(by_z[0].source_handles) == lower
    assert by_z[0].inferred_type == "kitchen"
    assert by_z[8].source_handles == [upper.dxf.handle]
    assert by_z[8].centroid.x == 2.5 and by_z[8].inferred_type == "office"
    # Convert both floor elevations and quantities to the schedule units.
    floors = [r for r in compare_takeoff(path, path, unit="in").rows if r.category.value == "area"]
    assert [(r.scope, r.before, r.delta) for r in floors] == [
        ("Enclosed area at elevation 0 in", 3600, 0),
        ("Enclosed area at elevation 96 in", 3600, 0),
    ]
    assert {i.notes for row in floors for i in row.before_items} == {
        "Perimeter: 240.0 in, floor elevation 0 in, measured on native wall coordinates, "
        "type basis: label "
        f"(text handles: {kitchen.dxf.handle})",
        "Perimeter: 240.0 in, floor elevation 96 in, type basis: label "
        f"(text handles: {office.dxf.handle})",
    }


@pytest.mark.parametrize(("units", "scale"), [(ezdxf.units.FT, 1), (ezdxf.units.MM, 304.8)])
def test_room_label_belongs_to_one_interior_in_each_unit(tmp_path, units, scale):
    from ezdxf.enums import TextEntityAlignment

    doc = ezdxf.new()
    doc.units = units
    msp = doc.modelspace()
    for start in (0, 10):
        msp.add_lwpolyline(
            [
                (scale * x, scale * y)
                for x, y in [(start, 0), (start + 10, 0), (start + 10, 10), (start, 10)]
            ],
            close=True,
        )
    label = msp.add_text("OFFICE 101").set_placement(
        (9 * scale, 5 * scale), align=TextEntityAlignment.CENTER
    )
    label.dxf.insert = (15 * scale, 5 * scale)
    msp.add_text("STAIR", dxfattribs={"insert": (10 * scale, 5 * scale)})
    msp.add_text("105", dxfattribs={"insert": (5 * scale, 5 * scale)})
    msp.add_mtext("EMBEDDED", dxfattribs={"insert": (15 * scale, 5 * scale)})
    target = tmp_path / "rooms.dxf"
    doc.saveas(target)
    left, right = sorted(detect_zones(load_dxf(target)).zones, key=lambda z: z.centroid.x)
    assert (left.inferred_type, left.classification_basis, left.label_handles) == (
        "office",
        "label",
        [label.dxf.handle],
    )
    assert (right.inferred_type, right.classification_basis, right.label_handles) == (
        "room",
        "area_sq_ft",
        [],
    )


def test_room_labels_exclude_holes_and_preserve_conflicts(tmp_path):
    doc = ezdxf.new()
    doc.units = ezdxf.units.FT
    model = doc.modelspace()
    for lo, hi in [(0, 20), (5, 15)]:
        coords = [(lo, lo), (hi, lo), (hi, hi), (lo, hi), (lo, lo)]
        for start, end in zip(coords[:-1], coords[1:], strict=True):
            model.add_line(start, end)
    kitchen = model.add_mtext("Kitchen", dxfattribs={"insert": (6, 6)})
    office = model.add_text("OFFICE", dxfattribs={"insert": (8, 8)})
    store = model.add_text("STORAGE", dxfattribs={"insert": (2, 2)})
    path = tmp_path / "nested.dxf"
    doc.saveas(path)
    result = detect_zones(load_dxf(path))
    inner, outer = sorted(result.zones, key=lambda z: z.area)
    assert inner.inferred_type == "unknown" and inner.classification_basis == "conflicting_labels"
    assert inner.label_handles == [kitchen.dxf.handle, office.dxf.handle]
    assert (outer.inferred_type, outer.label_handles) == ("storage", [store.dxf.handle])
    assert result.total_area == 400 and not result.warnings


def test_room_labels_abstain_in_overlapping_interiors_and_unitless_drawing(tmp_path):
    doc = ezdxf.new()
    doc.units = 0
    model = doc.modelspace()
    for start in (0, 5):
        model.add_lwpolyline(
            [(start, 0), (start + 10, 0), (start + 10, 10), (start, 10)], close=True
        )
    model.add_text("BEDROOM", dxfattribs={"insert": (7, 7)})
    path = tmp_path / "overlap.dxf"
    doc.saveas(path)
    result = detect_zones(load_dxf(path))
    assert len(result.zones) == 2 and result.total_area is None
    assert all(
        z.inferred_type == "unknown"
        and z.classification_basis == "unknown_scale"
        and not z.label_handles
        for z in result.zones
    )


def test_signed_rooms_on_implicit_layers_and_archived_verification(tmp_path):
    from cad_dxf_agent.core.takeoff_comparison import compare_takeoff

    source = tmp_path / "implicit.dxf"
    declared = tmp_path / "declared.dxf"
    doc = ezdxf.new(units=ezdxf.units.FT)
    model = doc.modelspace()
    corners = [(0, 0), (10, 0), (10, 10), (0, 10)]
    for start, end in zip(corners, corners[1:] + corners[:1], strict=True):
        model.add_line(start, end, dxfattribs={"layer": "Wall"})
    model.add_lwpolyline(corners, close=True, dxfattribs={"layer": "ANNOTATION"})
    label = model.add_text("OFFICE", dxfattribs={"insert": (5, 5), "layer": "TEXT"})
    doc.saveas(source)
    doc.layers.add("WALL")
    doc.saveas(declared)
    current = compare_takeoff(source, declared, unit="ft")
    row = next(r for r in current.rows if r.category.value == "area")
    assert (row.before, row.after, row.delta, row.status) == (100, 100, 0, "unchanged")
    assert all(
        item.name.startswith("Office") and label.dxf.handle in item.notes
        for item in [*row.before_items, *row.after_items]
    )
    old = compare_takeoff(source, declared, unit="ft", version=7)
    assert not any(row.category.value == "area" for row in old.rows)


@pytest.mark.parametrize(
    ("units", "scale", "old_type"),
    [
        (ezdxf.units.FT, 1, "Office"),
        (ezdxf.units.MM, 304.8, "Open Area"),
    ],
)
def test_saved_room_type_rules_and_current_geometry_agree_on_quantity(
    tmp_path, units, scale, old_type
):
    from cad_dxf_agent.core.takeoff_comparison import compare_takeoff

    doc = ezdxf.new(units=units)
    m = doc.modelspace()
    for start in (0, 10):
        m.add_lwpolyline(
            [
                (scale * x, scale * y)
                for x, y in [(start, 0), (start + 10, 0), (start + 10, 10), (start, 10)]
            ],
            close=True,
        )
    text = m.add_text("OFFICE", dxfattribs={"insert": (9 * scale, 5 * scale)})
    path = tmp_path / "units.dxf"
    doc.saveas(path)
    old = next(
        r
        for r in compare_takeoff(path, path, unit="ft", version=7).rows
        if r.category.value == "area"
    )
    new = next(r for r in compare_takeoff(path, path, unit="ft").rows if r.category.value == "area")
    assert [i.name.split(" (")[0] for i in old.before_items] == [old_type, old_type]
    assert [i.name.split(" (")[0] for i in new.before_items] == ["Office", "Room"]
    prior = next(
        r
        for r in compare_takeoff(path, path, unit="ft", version=9).rows
        if r.category.value == "area"
    )
    assert prior.row_id == old.row_id
    assert new.row_id != prior.row_id
    assert new.before == prior.before == old.before == 200
    assert new.before_items[0].entity_handles == old.before_items[0].entity_handles
    assert f"text handles: {text.dxf.handle}" in new.before_items[0].notes
    assert "type basis" not in old.before_items[0].notes


def test_mixed_open_walls_share_faces_in_world_coordinates(tmp_path):
    doc = ezdxf.new(units=2)
    m = doc.modelspace()
    # An inverted OCS puts these two edges at positive WCS X and elevation +8.
    corner = m.add_lwpolyline(
        [(0, 0), (-20, 0), (-20, 10)], dxfattribs={"extrusion": (0, 0, -1), "elevation": -8}
    )
    top = m.add_polyline2d([(20, 10), (0, 10)], dxfattribs={"elevation": (0, 0, 8)})
    left = m.add_line((0, 10, 8), (0, 0, 8))
    divider = m.add_lwpolyline([(10, 0), (10, 10)], dxfattribs={"elevation": 8})
    m.add_line((0, 10, 8), (-5, 15, 8))  # Endpoint-only contact supplies no boundary edge.
    path = tmp_path / "partition.dxf"
    doc.saveas(path)
    result = detect_zones(load_dxf(path), tolerance=0.01)
    assert result.total_area == pytest.approx(200)
    a, b = sorted(result.zones, key=lambda z: z.centroid.x)
    common = {e.dxf.handle for e in (corner, top, divider)}
    assert set(a.source_handles) == common | {left.dxf.handle}
    assert set(b.source_handles) == common
    assert all(z.area == 100 and z.perimeter == 40 and z.centroid.z == 8 for z in (a, b))


@pytest.mark.parametrize("case", ["gap", "floor", "layout", "tilt", "arc", "fitted"])
def test_open_wall_cannot_complete_face_with_incompatible_geometry(tmp_path, case):
    doc = ezdxf.new(units=2)
    model = doc.modelspace()
    model.add_line((0, 0), (12, 0))
    model.add_line((12, 0), (12, 10))
    model.add_line((12, 10), (0, 10))
    where = doc.layout() if case == "layout" else model
    if case == "fitted":
        wall = where.add_polyline2d([(0, 10), (0, 0)])
        wall.dxf.flags |= 2
    else:
        where.add_lwpolyline(
            [(0, 10, 1 if case == "arc" else 0), (0, 1 if case == "gap" else 0, 0)],
            format="xyb",
            dxfattribs={
                "elevation": 8 if case == "floor" else 0,
                "extrusion": (0, 1, 1) if case == "tilt" else (0, 0, 1),
            },
        )
    path = tmp_path / f"{case}.dxf"
    doc.saveas(path)
    assert detect_zones(load_dxf(path), tolerance=0.01).zone_count == 0


def test_native_room_faces_follow_crossings_and_shared_t_junctions(tmp_path):
    doc = ezdxf.new(units=4)
    walls = doc.modelspace()
    corners = [(0.2, 0.2), (20.3, 0.2), (20.3, 12.3), (0.2, 12.3)]
    for start, end in zip(corners, corners[1:] + corners[:1], strict=True):
        walls.add_line(start, end)
    v = walls.add_line((7.2, 0.2), (7.2, 12.3))
    h = walls.add_line((0.2, 4.4), (20.3, 4.4))
    drawing = tmp_path / "four-rooms.dxf"
    doc.saveas(drawing)
    result = detect_zones(load_dxf(drawing), tolerance=1)
    assert result.total_area == pytest.approx(20.1 * 12.1)
    assert result.zone_count == 4
    lower_left = min(result.zones, key=lambda z: z.centroid.x + z.centroid.y)
    assert lower_left.area == pytest.approx(7 * 4.2)
    assert lower_left.perimeter == pytest.approx(2 * (7 + 4.2))
    assert (lower_left.centroid.x, lower_left.centroid.y) == pytest.approx((3.7, 2.3))
    assert (7.2, 4.4) in {(p.x, p.y) for p in lower_left.boundary}
    assert {v.dxf.handle, h.dxf.handle} <= set(lower_left.source_handles)


def test_native_hole_and_inner_room_share_the_same_boundary(tmp_path):
    doc = ezdxf.new(units=4)
    model = doc.modelspace()
    for x, y, size in ((0.1, 0.1, 10.2), (3.2, 3.2, 2.1)):
        corners = [(x, y), (x + size, y), (x + size, y + size), (x, y + size)]
        for start, end in zip(corners, corners[1:] + corners[:1], strict=True):
            model.add_line(start, end)
    path = tmp_path / "nested.dxf"
    doc.saveas(path)
    result = detect_zones(load_dxf(path), tolerance=1)
    inner, outer = sorted(result.zones, key=lambda z: z.area)
    assert outer.area == pytest.approx(10.2**2 - 2.1**2)
    assert outer.perimeter == pytest.approx(4 * (10.2 + 2.1))
    assert inner.area == pytest.approx(2.1**2)
    (hole,) = outer.holes
    assert {(p.x, p.y) for p in hole} == {(p.x, p.y) for p in inner.boundary}
    assert result.total_area == pytest.approx(10.2**2)


def test_grid_join_fallback_stays_with_its_connected_rooms(tmp_path):
    doc = ezdxf.new(units=4)
    walls = doc.modelspace()
    for x, width, gap in ((0.2, 20.1, 0.1), (100.2, 8.1, 0)):
        t, b = 10.3, 0.2
        for a, end in [
            ((x + gap, b), (x + width, b)),
            ((x + width, b), (x + width, t)),
            ((x + width, t), (x, t)),
            ((x, t), (x, b)),
        ]:
            walls.add_line(a, end)
    # The exact right-hand face shares its boundary with the gap-dependent left face.
    walls.add_line((8.2, 0.2), (8.2, 10.3))
    p = tmp_path / "gap-and-neighbor.dxf"
    doc.saveas(p)
    result = detect_zones(load_dxf(p), tolerance=1)
    a, b, independent = sorted(result.zones, key=lambda zone: zone.centroid.x)
    assert (a.wall_geometry, b.wall_geometry, independent.wall_geometry) == (
        "join_grid",
        "join_grid",
        "native",
    )
    assert (a.area, b.area) == (80, 120)
    assert independent.area == pytest.approx(8.1 * 10.1)
    assert result.total_area == pytest.approx(200 + 8.1 * 10.1)

    from cad_dxf_agent.core.takeoff_engine import generate_takeoff

    report = generate_takeoff(load_dxf(p), zones=result, unit="mm")
    notes = [i.notes for i in report.items if i.category == "area"]
    assert sum("measured on the wall join grid" in note for note in notes) == 2
    assert sum("measured on native wall coordinates" in note for note in notes) == 1
