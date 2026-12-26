"""Synthetic, independently addressable revision schedules on two paper layouts."""

from pathlib import Path

import ezdxf
from ezdxf.entities import factory
from ezdxf.lldxf.extendedtags import ExtendedTags

ROOT = Path(__file__).parent
TAGS = ("REV", "DATE", "DESC", "BY")
ORIGINAL = ("A", "2026-10-12", "Issued for review", "JD")


def build():
    doc = ezdxf.new("R2013", units=4)
    doc.layers.new("Sheet")
    doc.layers.new("Seal").lock()
    block = doc.blocks.new("ISSUE_BOX")
    for index, x in enumerate((0, 20, 57, 145)):
        block.add_text(TAGS[index], dxfattribs={"insert": (x, 28), "height": 2})
        for row in (1, 2, 3):
            block.add_attdef(f"{TAGS[index]}_{row}", (x, 28 - 7 * row), height=2)
    for y in range(4, 34, 7):
        block.add_line((0, y), (165, y))
    doc.layouts.rename("Layout1", "A-101")
    for sheet in (doc.layout("A-101"), doc.layouts.new("A-102")):
        ref = sheet.add_blockref(block.name, (20, 10), dxfattribs={"layer": "Sheet"})
        values = {f"{tag}_1": v for tag, v in zip(TAGS, ORIGINAL, strict=True)}
        if sheet.name == "A-102":
            values.update(
                {"REV_2": "B", "DATE_2": "2026-11-12", "DESC_2": "Field check", "BY_2": "KP"}
            )
        ref.add_auto_attribs(values)
        sheet.add_text("SEALED", dxfattribs={"insert": (190, 15), "layer": "Seal"})
    sheet = doc.layouts.new("Grid")
    for y in (5, 15, 25, 35):
        sheet.add_line((0, y), (170, y))
    for x in (0, 22, 55, 150, 170):
        sheet.add_line((x, 5), (x, 35))
    for i, row in enumerate([TAGS, ORIGINAL, ("", "", "", "")]):
        for col, x in enumerate([2, 24, 57, 152]):
            attrs = {"insert": (x, 30 - i * 10), "layer": "Sheet"}
            if col == 2:
                sheet.add_mtext(row[col], dxfattribs={**attrs, "char_height": 2})
            else:
                sheet.add_text(row[col], dxfattribs={**attrs, "height": 2})
    doc.modelspace().add_line((0, 0), (75, 0))
    doc.saveas(ROOT / "sheets.dxf")
    # A native table and a missing external master are inventory-only controls.
    doc = ezdxf.new("R2013", units=4)
    doc.add_xref_def(filename="outside.dxf", name="BORDER")
    doc.layout().add_blockref("BORDER", (0, 0))
    doc.blocks.new("*T1")
    data = [
        (0, "ACAD_TABLE"),
        (5, doc.entitydb.next_handle()),
        (330, doc.layout().block_record_handle),
        (100, "AcDbEntity"),
        (8, "0"),
        (100, "AcDbBlockReference"),
        (2, "*T1"),
        (10, 0.0),
        (20, 0.0),
        (30, 0.0),
        (100, "AcDbTable"),
        (91, 2),
        (92, 4),
    ]
    table = factory.load(ExtendedTags.from_text("".join(f"{k}\n{v}\n" for k, v in data)), doc)
    doc.entitydb.add(table)
    doc.layout().add_entity(table)
    doc.saveas(ROOT / "unsupported.dxf")


if __name__ == "__main__":
    build()
