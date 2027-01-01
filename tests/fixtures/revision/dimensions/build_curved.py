"""Generate two native angle and circular dimension controls for independent replay."""

import math
from pathlib import Path

import ezdxf
from build_sheet import attach


def build(units, name, *, arc=False):
    doc = ezdxf.new("R2013", units=units)
    m = doc.modelspace()
    doc.layers.new("Survey").lock()
    doc.dimstyles.new(
        "Shop",
        dxfattribs=dict(
            dimadec=1,
            dimaunit=0,
            dimdec=2,
            dimlunit=2,
            dimlfac=1,
            dimasz=2,
            dimtxt=2,
            dimtad=1,
            dimdsep=46,
            dimexo=1,
            dimexe=1,
            dimgap=0.5,
            dimclrd=0,
            dimclre=0,
            dimclrt=0,
        ),
    )
    base = m.add_line((0, 0), (40, 0))
    upright = m.add_line((0, 0), (0, 40))
    circle = m.add_arc((90, 0), 20, 300, 255) if arc else m.add_circle((90, 0), 20)
    m.add_line((0, 0), (0, 40), dxfattribs={"layer": "Survey"})

    def link(style, flags, references):
        renderer = style.render()
        dim = style.dimension
        dim.dxf.actual_measurement = renderer.measurement.raw_value
        attach(doc, dim, flags, references)

    first = (upright, 13, upright.dxf.start)
    second = (upright, 1, upright.dxf.end)
    third = (base, 13, base.dxf.start)
    fourth = (base, 1, base.dxf.end)
    link(
        m.add_angular_dim_2l((25, 25), ((0, 0), (0, 40)), ((0, 0), (40, 0)), dimstyle="Shop"),
        15,
        [first, second, third, fourth],
    )
    link(
        m.add_angular_dim_3p((13, 13), (0, 0), (40, 0), (0, 40), dimstyle="Shop", text="FIELD"),
        7,
        [fourth, second, third],
    )
    for method, angle in [(m.add_radius_dim, 0), (m.add_diameter_dim, 60)]:
        link(
            method(center=(90, 0), radius=20, angle=angle, dimstyle="Shop"),
            2,
            [(circle, 3, circle.dxf.center)],
        )
    assert math.isclose(m.query("DIMENSION").first.dxf.actual_measurement, math.pi / 2)
    prefix = "arc" if arc else "angles"
    doc.saveas(Path(__file__).with_name(f"{prefix}-{name}.dxf"))


if __name__ == "__main__":
    build(4, "mm")
    build(1, "in")
    build(4, "mm", arc=True)
    build(1, "in", arc=True)
