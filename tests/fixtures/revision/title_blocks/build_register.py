"""Add a five-row register to the two existing issue sheets and their short grid."""

from pathlib import Path

import ezdxf

ROOT = Path(__file__).parent
HISTORY = (
    ("A", "2026-10-12", "Issued for review", "JD"),
    ("B", "2026-11-12", "Field check", "KP"),
    ("C", "2026-12-10", "Survey incorporated", "TH"),
)


def add_register(sheet, count=5, *, history=HISTORY, left=18.5, widths=(25, 37, 108, 20)):
    edges = [left]
    for width in widths:
        edges.append(edges[-1] + width)
    bottom = 12
    top = bottom + (count + 1) * 10
    for y in range(bottom, top + 1, 10):
        sheet.add_line((edges[-1], y), (edges[0], y))
    for x in reversed(edges):
        sheet.add_line((x, bottom), (x, top))
    # Entity order must not determine the chronological order or column mapping.
    rows = [("REV", "DATE", "DESC", "BY"), *history, *[("",) * 4] * (count - len(history))]
    handles = []
    for i in reversed(range(len(rows))):
        row = []
        for j in reversed(range(4)):
            attrs = {"insert": (edges[j] + 2, top - 5 - 10 * i), "layer": "Sheet"}
            if j == 2:
                cell = sheet.add_mtext(rows[i][j], dxfattribs={**attrs, "char_height": 2})
            else:
                cell = sheet.add_text(rows[i][j], dxfattribs={**attrs, "height": 2})
            row.append(cell.dxf.handle)
        handles.append(tuple(reversed(row)))
    return list(reversed(handles[:-1]))


if __name__ == "__main__":
    doc = ezdxf.readfile(ROOT / "sheets.dxf")
    register = doc.layouts.new("Register")
    add_register(register)
    register.add_text("SEALED", dxfattribs={"insert": (235, 15), "layer": "Seal"})
    doc.saveas(ROOT / "register.dxf")
