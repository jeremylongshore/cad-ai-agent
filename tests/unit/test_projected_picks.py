"""Selection and WebGL preparation against the native geometry in saved DXFs."""

import math

import ezdxf
import pytest
from ezdxf.math import Vec2, Vec3

from cad_dxf_agent.core.drawing_picker import DrawingPicker
from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.core.plan_view import projected_view


@pytest.mark.parametrize("normal", [(0, 0, -1), (0, 1, 0), (2, -3, 5), (1, 2, -3)])
def test_circle_and_wrapped_arc_select_by_world_stroke(tmp_path, normal):
    doc = ezdxf.new()
    model = doc.modelspace()
    sheet = doc.layouts.new("Detail")
    arc = sheet.add_arc((30, 5, 7), 9, 280, 160, dxfattribs={"extrusion": normal})
    circle = model.add_circle((30, 5, 7), 9, dxfattribs={"extrusion": normal})
    path = tmp_path / "curves.dxf"
    doc.saveas(path)
    context = load_dxf(path)
    picker = DrawingPicker(context.entities)
    center = arc.ocs().to_wcs(arc.dxf.center)
    ref = context.index.get_by_handle(arc.dxf.handle)
    assert (ref.world_insert_point.x, ref.world_insert_point.y) == pytest.approx(
        (center.x, center.y)
    )
    # Determine the expected extent independently using the library's native world vertices.
    pts = [Vec2(p) for p in arc.vertices(280 + i * 240 / 6000 for i in range(6001))]
    box = picker.bounds(ref)
    for axis in ("x", "y"):
        coords = [getattr(p, axis) for p in pts]
        assert getattr(box.extmin, axis) == pytest.approx(min(coords), abs=1e-5)
        assert getattr(box.extmax, axis) == pytest.approx(max(coords), abs=1e-5)
    for angle in (280, 324.123, 85.67, 160):
        (point,) = arc.vertices([angle])
        hits = picker.near(point.x, point.y, 1e-7, 3)
        assert {e.handle for e, _ in hits} == {arc.dxf.handle, circle.dxf.handle}
        assert [e.handle for e, _ in picker.near(point.x, point.y, 1e-7, 2, "detail")] == [
            arc.dxf.handle
        ]
    if normal[2] != 0:
        (outside,) = arc.vertices([240])
        assert not picker.near(outside.x, outside.y, 0.001, 2, "Detail")
        assert not picker.near(center.x, center.y, 0.001, 2)


@pytest.mark.parametrize("classic", [False, True])
@pytest.mark.parametrize("normal", [(0, 0, -1), (2, 1, -3), (0, 1, 0)])
def test_bulges_and_closing_segment_follow_the_native_plane(tmp_path, classic, normal):
    doc = ezdxf.new()
    m = doc.modelspace()
    vertices = [(0, 0, -0.5), (8, 3, 0.3), (2, 8, 0)]
    if classic:
        poly = m.add_polyline2d(
            vertices,
            format="xyb",
            close=True,
            dxfattribs={"extrusion": normal, "elevation": (0, 0, 9)},
        )
    else:
        poly = m.add_lwpolyline(
            vertices, format="xyb", close=True, dxfattribs={"extrusion": normal, "elevation": 9}
        )
    path = tmp_path / "path.dxf"
    doc.saveas(path)
    picker = DrawingPicker(load_dxf(path).entities)
    native = list(poly.virtual_entities())
    assert [e.dxftype() for e in native] == ["ARC", "ARC", "LINE"]
    for element in native:
        if element.dxftype() == "ARC":
            sample = element.vertices(element.angles(13))
        else:
            sample = [element.dxf.start.lerp(element.dxf.end, 0.43)]
        for p in sample:
            assert [e.handle for e, _ in picker.near(p.x, p.y, 1e-7, 2)] == [poly.dxf.handle]


def test_partial_oblique_ellipse_distance_and_display_agree_with_native(tmp_path):
    doc = ezdxf.new()
    normal = Vec3(1, 2, -3).normalize()
    major = normal.cross(Vec3(4, 1, 0)).normalize(32)
    native = doc.modelspace().add_ellipse(
        (601234, 4056789, 30),
        major,
        ratio=0.3,
        start_param=3.8,
        end_param=1.4,
        dxfattribs={"extrusion": normal},
    )
    path = tmp_path / "survey.dxf"
    doc.saveas(path)
    source = path.read_bytes()
    context = load_dxf(path)
    picker = DrawingPicker(context.entities)
    t = 0.4
    point, ahead = [Vec2(p) for p in native.vertices([t, t + 1e-6])]
    query = point + (ahead - point).orthogonal().normalize(0.12)
    assert not picker.near(query.x, query.y, 0.1199, 1)
    [(hit, distance)] = picker.near(query.x, query.y, 0.1201, 1)
    assert hit.handle == native.dxf.handle and distance == pytest.approx(0.12, abs=1e-7)
    view = tmp_path / "plan.dxf"
    view.write_bytes(projected_view(path, context))
    (projected,) = ezdxf.readfile(view).modelspace().query("ELLIPSE")
    assert projected.dxf.extrusion == (0, 0, 1)
    for actual, expected in zip(
        sorted([tuple(Vec2(projected.start_point)), tuple(Vec2(projected.end_point))]),
        sorted([tuple(Vec2(native.start_point)), tuple(Vec2(native.end_point))]),
        strict=True,
    ):
        assert actual == pytest.approx(expected, abs=1e-7, rel=0)
    for p in projected.vertices(projected.params(40)):
        assert picker.near(p.x, p.y, 1e-7, 1)
    (missing,) = native.vertices([math.pi])
    assert not picker.near(missing.x, missing.y, 0.01, 1)
    assert path.read_bytes() == source


def test_reflected_endpoint_picks_at_zero_radius(tmp_path):
    doc = ezdxf.new()
    arc = doc.modelspace().add_arc((-19, 3, -7), 2, 0, 90, dxfattribs={"extrusion": (0, 0, -1)})
    path = tmp_path / "reflected.dxf"
    doc.saveas(path)
    picker = DrawingPicker(load_dxf(path).entities)
    [(hit, distance)] = picker.near(17, 3, 0, 1)
    assert hit.handle == arc.dxf.handle and distance == 0
    assert picker.near(17, 3 - 1e-7, 0, 1) == []
