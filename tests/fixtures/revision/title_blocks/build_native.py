"""Create synthetic embedded table values for a read-only sheet comparison.

No proxy graphics, linked data objects, or native CAD save fidelity are implied.
"""

from pathlib import Path

import ezdxf
from ezdxf.entities import factory
from ezdxf.lldxf.extendedtags import ExtendedTags

ROOT = Path(__file__).parent


def cell(text, merged=False):
    yield from [(171, 1), (172, 0), (173, int(merged)), (174, 0), (175, 1), (176, 1)]
    yield from [(91, 0), (178, 0), (145, 0.0), (92, 0), (301, "CELL_VALUE")]
    if text:
        yield from [(93, 2), (90, 4), (1, text)]
    else:
        yield from [(93, 3), (90, 0), (91, 0)]
    yield from [(94, 0), (300, ""), (302, text), (304, "ACVALUE_END")]


# Zero-based addresses in a separate inspection fixture. A fifth row of
# deliberately non-issuable typed values exercises review and replay.
EXAMPLES = {
    (2, 2): (4, 4, [(1, "Issued for review")], "%tc1", "ISSUED FOR REVIEW"),
    (3, 2): (4, 4, [(1, "Pipe clearance")], "%tc1", "WITHDRAWN"),
    (4, 0): (6, 1, [(91, 0)], "", "0"),
    (4, 1): (5, 1, [], "", ""),
    (4, 2): (4, 4, [(1, "verify")], "%custom", "VERIFY"),
    (4, 3): (6, 4, [(1, "%<Ref>%")], "", "JD"),
}


def drawing(revised=False, *, formats=False):
    doc = ezdxf.new("R2013", units=4)
    doc.layouts.rename("Layout1", "A-301")
    doc.layers.new("Revisions").lock()
    doc.modelspace().add_line((0, 0), (140, 0))
    sheet = doc.layout()
    block = doc.blocks.new("*T1")
    data = [
        (0, "ACAD_TABLE"),
        (5, doc.entitydb.next_handle()),
        (330, sheet.block_record_handle),
        (100, "AcDbEntity"),
        (67, 1),
        (8, "Revisions"),
        (100, "AcDbBlockReference"),
        (2, block.name),
        (10, 25),
        (20, 90),
        (30, 0),
        (100, "AcDbTable"),
        (343, block.block_record_handle),
        (11, 1),
        (21, 0),
        (31, 0),
        (90, 22),
        (91, 5),
        (92, 4),
        (93, 0),
        (94, 0),
        (95, 0),
        (96, 0),
        *[(141, 10)] * 5,
        *[(142, 50)] * 4,
    ]
    rows = [
        ("REVISIONS", "", "", ""),
        ("REV", "DATE", "DESCRIPTION", "BY"),
        ("A", "2026-10-05", "Issued for bid" if revised else "Issued for review", "JD"),
        ("B", "2026-11-14", "Pipe clearance", "" if revised else "KP"),
        ("C", "2026-12-26", "Valve relocated", "TH") if revised else ("",) * 4,
    ]
    for i, row in enumerate(rows):
        for j, text in enumerate(row):
            fields = list(cell(text, merged=i == 0 and j > 0))
            if i == j == 0:
                fields[4] = (175, 4)
            if formats and (i, j) in EXAMPLES:
                flags, storage, payload, fmt, text = EXAMPLES[i, j]
                fields[fields.index((301, "CELL_VALUE")) + 1 :] = [
                    (93, flags),
                    (90, storage),
                    *payload,
                    (94, 0),
                    (300, fmt),
                    (302, text),
                    (304, "ACVALUE_END"),
                ]
            data.extend(fields)
            if text:
                block.add_mtext(
                    text, dxfattribs={"insert": (j * 50 + 2, -i * 10 - 5), "char_height": 2}
                )
    for i in range(6):
        block.add_line((0, -i * 10), (200, -i * 10))
    for j in range(5):
        block.add_line((j * 50, 0 if j in (0, 4) else -10), (j * 50, -50))
    table = factory.load(ExtendedTags.from_text("".join(f"{k}\n{v}\n" for k, v in data)), doc)
    doc.entitydb.add(table)
    sheet.add_entity(table)
    return doc


if __name__ == "__main__":
    drawing(formats=True).saveas(ROOT / "native-format.dxf")
    for state in ("issued", "revised"):
        drawing(state == "revised").saveas(ROOT / f"native-{state}.dxf")
