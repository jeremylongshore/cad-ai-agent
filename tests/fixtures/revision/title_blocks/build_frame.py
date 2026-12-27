"""Independent blank revision register in the model and on a second sheet."""

from pathlib import Path

import ezdxf


def frame(layout, count=3, left=12):
    xs = [left + offset for offset in (0, 26, 63, 163, 188)]
    top = 88
    bottom = top - 10 * (count + 1)
    attrs = {"layer": "Rules"}
    outline = layout.add_lwpolyline(
        [(xs[-1], bottom), (left, bottom), (left, top), (xs[-1], top)],
        close=True,
        dxfattribs=attrs,
    )
    for x in reversed(xs[1:-1]):
        layout.add_line((x, top), (x, bottom), dxfattribs=attrs)
    for k in range(count):
        y = bottom + (k + 1) * 10
        layout.add_line((left, y), (xs[-1], y), dxfattribs=attrs)
    for x, tag in zip(xs[:-1], ("REV", "DATE", "DESCRIPTION", "BY"), strict=True):
        layout.add_text(
            tag,
            dxfattribs={
                "layer": "Revisions",
                "height": 2,
                "valign": 2,
                "insert": (x + 1.5, top - 6),
                "align_point": (x + 1.5, top - 5),
            },
        )
    return outline.dxf.handle


def drawing():
    doc = ezdxf.new("R2013", units=4)
    for layer in ["Rules", "Revisions", "Control"]:
        doc.layers.add(layer)
    doc.layers.get("Control").lock()
    model = doc.modelspace()
    model.add_line((-5, 0), (3, 2), dxfattribs={"layer": "Control"})
    model.add_lwpolyline([(0, 0), (245, 0), (245, 120), (0, 120)], close=True)
    frame(model)
    frame(doc.layouts.new("Issue sheet"), count=2, left=22)
    return doc


if __name__ == "__main__":
    drawing().saveas(Path(__file__).with_name("frame.dxf"))
