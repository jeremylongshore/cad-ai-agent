"""A hole located from a shop datum, coincident with a locked survey control."""

from pathlib import Path

import ezdxf
from build_sheet import attach


def build():
    doc = ezdxf.new("R2013", units=4)
    model = doc.modelspace()
    doc.layers.new("Survey").lock()
    doc.dimstyles.new(
        "Shop",
        dxfattribs=dict(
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
    datum = model.add_line((10, 20), (90, 20))
    hole = model.add_circle((50, 45), 4)
    model.add_circle((50, 45), 4, dxfattribs={"layer": "Survey"})
    origin = (datum, 13, datum.dxf.start)
    center = (hole, 3, hole.dxf.center)
    for location, offset, axis, mask, picks, label in [
        (hole.dxf.center, (8, 30), 1, 3, [origin, center], "<>"),
        (hole.dxf.center, (32, -6), 0, 2, [center], "<>"),
        ((95, 12), (0, -25), 1, 1, [origin], "FIELD"),
    ]:
        style = model.add_ordinate_dim(
            location, offset, axis, origin=datum.dxf.start, dimstyle="Shop", text=label
        )
        renderer = style.render()
        style.dimension.dxf.actual_measurement = renderer.measurement.raw_value
        attach(doc, style.dimension, mask, picks)
    doc.saveas(Path(__file__).with_name("ordinate.dxf"))


if __name__ == "__main__":
    build()
