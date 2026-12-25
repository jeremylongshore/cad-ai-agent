"""Generate a synthetic native association control with two coincident source lines."""

from pathlib import Path

import ezdxf
from ezdxf.entities import factory
from ezdxf.lldxf.extendedtags import ExtendedTags


def associate(doc, dim, line):
    attach(doc, dim, 3, [(line, 1, line.dxf.start), (line, 1, line.dxf.end)])


def attach(doc, dim, flags, references):
    extension = dim.new_extension_dict()
    owner = extension.dictionary.dxf.handle
    handle = doc.entitydb.next_handle()
    tags = [
        (0, "DIMASSOC"),
        (5, handle),
        (102, "{ACAD_REACTORS"),
        (330, owner),
        (102, "}"),
        (330, owner),
        (100, "AcDbDimAssoc"),
        (330, dim.dxf.handle),
        (90, flags),
        (70, 0),
        (71, 0),
    ]
    for source, snap, point in references:
        tags.extend(
            [
                (1, "AcDbOsnapPointRef"),
                (72, snap),
                (331, source.dxf.handle),
                (73, 2),
                (91, 0),
                (40, 0.0),
                (10, point.x),
                (20, point.y),
                (30, point.z),
                (75, 0),
            ]
        )
    text = "".join(f"{code}\n{value}\n" for code, value in tags)
    obj = factory.load(ExtendedTags.from_text(text), doc)
    doc.entitydb.add(obj)
    doc.objects.add_object(obj)
    extension["ACAD_DIMASSOC"] = obj
    for entity in (dim, *dict.fromkeys(source for source, _, _ in references)):
        entity.append_reactor_handle(handle)


def build(*, explicit_style=False):
    doc = ezdxf.new("R2013", units=4)
    model = doc.modelspace()
    doc.layers.new("Survey").lock()
    doc.dimstyles.new("Shop", dxfattribs={"dimdec": 2, "dimlfac": 1.0, "dimlunit": 2})
    if explicit_style:
        style = doc.dimstyles.get("Shop")
        for key in (
            "dimasz",
            "dimexo",
            "dimexe",
            "dimtxt",
            "dimgap",
            "dimtad",
            "dimclrd",
            "dimclre",
            "dimclrt",
        ):
            setattr(style.dxf, key, getattr(style.dxf, key))
    ends = {"p1": (0, 0), "p2": (120, 0)}
    driver = model.add_line((0, 0), (120, 0))
    other = model.add_line((0, 0), (120, 0), dxfattribs={"layer": "Survey"})
    for y, source in [(15, driver), (30, other), (45, None), (60, driver)]:
        dim = model.add_linear_dim(
            base=(0, y), **ends, dimstyle="Shop", text="FIELD" if y == 60 else "<>"
        )
        dim.render()
        if source:
            associate(doc, dim.dimension, source)
    slope = model.add_line((0, -20), (30, -60))
    aligned = model.add_aligned_dim(
        p1=(0, -20), p2=(30, -60), distance=10, dimstyle="Shop", override={"dimdec": 3}
    )
    aligned.render()
    aligned.dimension.dxf.dimtype = (aligned.dimension.dxf.dimtype & ~15) | 1
    associate(doc, aligned.dimension, slope)
    paper = doc.layout()
    paper.add_linear_dim(base=(0, 20), **ends, dimstyle="Shop").render()
    doc.saveas(Path(__file__).with_name("styled.dxf" if explicit_style else "shop.dxf"))


if __name__ == "__main__":
    build()
    build(explicit_style=True)
