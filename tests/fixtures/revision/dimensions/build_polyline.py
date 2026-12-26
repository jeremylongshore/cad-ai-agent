"""Generate a plate outline with an arc, a closing edge and linked dimensions."""

from pathlib import Path

import ezdxf
from build_sheet import attach
from ezdxf.lldxf.types import DXFTag, DXFVertex


def build(*, classic=False):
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
    outline = [(0, 0, 0, 0, 0), (80, 0, 1, 2, 0.25), (80, 60, 0, 0, 0), (0, 60, 0, 0, 0)]
    add_path = model.add_polyline2d if classic else model.add_lwpolyline
    attrs = {"default_start_width": 0.4, "default_end_width": 0.6} if classic else {}
    plate = add_path(outline, format="xyseb", close=True, dxfattribs=attrs)
    add_path(outline, format="xyseb", close=True, dxfattribs={**attrs, "layer": "Survey"})
    stop = model.add_line((120, 0), (120, 60))

    def link(style, mask, refs):
        renderer = style.render()
        dim = style.dimension
        dim.dxf.actual_measurement = renderer.measurement.raw_value
        attach(doc, dim, mask, [(src, 1 if end else 13, point) for src, _, end, point in refs])
        tags = dim.get_extension_dict()["ACAD_DIMASSOC"].xtags.get_subclass("AcDbDimAssoc")
        index = -1
        for pos, (code, _) in enumerate(tags):
            if code == 1:
                index += 1
            elif code == 91:
                tags[pos] = DXFTag(91, refs[index][1])
            elif code == 40:
                tags[pos] = DXFTag(40, float(refs[index][2]))
            elif code == 10 and mask == 2:
                tags[pos] = DXFVertex(10, (0, 0, 2e50))

    a, b, c, _ = plate.points_in_wcs() if classic else plate.vertices_in_wcs()
    link(
        model.add_linear_dim(base=(0, -12), p1=a, p2=b, dimstyle="Shop"),
        3,
        [(plate, 4, True, a), (plate, 1, True, b)],
    )
    link(
        model.add_linear_dim(base=(0, 76), p1=c, p2=stop.dxf.end, dimstyle="Shop"),
        3,
        [(plate, 2, True, c), (stop, 0, True, stop.dxf.end)],
    )
    aligned = model.add_aligned_dim(p1=(0, 0), p2=c, distance=10, dimstyle="Shop")
    link(aligned, 2, [(plate, 3, False, c)])
    aligned.dimension.dxf.dimtype = (aligned.dimension.dxf.dimtype & ~15) | 1
    link(
        model.add_ordinate_dim(b, (8, -36), 1, origin=(-10, 0), dimstyle="Shop"),
        2,
        [(plate, 1, True, b)],
    )
    doc.saveas(Path(__file__).with_name("classic-plate.dxf" if classic else "plate.dxf"))


if __name__ == "__main__":
    build()
    build(classic=True)
