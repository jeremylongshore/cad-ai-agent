"""Straight PDF wall segments must keep their endpoints through conversion."""

import sys

import ezdxf
import pypdfium2 as pdfium
import pytest
from fpdf import FPDF

from cad_dxf_agent.core.converter import PDF_PAGE_GAP, convert_to_dxf
from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.core.zone_detector import detect_zones


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_imported_triangle_preserves_paths_on_each_layout_page(tmp_path, monkeypatch, rotation):
    source, transformed = tmp_path / "floor.pdf", tmp_path / "sheets.pdf"
    vertices = [(30, 90), (90, 30), (150, 90)]
    pdf = FPDF(unit="pt", format=(200, 300))
    for _ in range(2):
        pdf.add_page()
        for start, end in zip(vertices, vertices[1:] + vertices[:1], strict=True):
            pdf.line(*start, *end)
    pdf.output(source)
    with pdfium.PdfDocument(source) as pages:
        page = pages[1]
        page.set_mediabox(20, 30, 220, 330)
        page.set_rotation(rotation)
        page.close()
        pages.save(transformed)

    monkeypatch.setitem(sys.modules, "fitz", None)
    result = convert_to_dxf(transformed, output_dir=tmp_path)
    assert result.success, result.error
    msp = ezdxf.readfile(result.output_path).modelspace()

    raw = [(x, 300 - y) for x, y in vertices]
    transformed_vertices = []
    for x, y in raw:
        # Rotate the MediaBox-local PDF point into bottom-left drawing coordinates.
        u, v = x - 20, y - 30
        rx, ry = {0: (u, v), 90: (v, 200 - u), 180: (200 - u, 300 - v), 270: (300 - v, u)}[rotation]
        transformed_vertices.append((200 + PDF_PAGE_GAP + rx, ry))

    for layer, expected in [("0", raw), ("PDF_PAGE_2", transformed_vertices)]:
        lines = list(msp.query(f'LINE[layer=="{layer}"]'))
        assert len(lines) == 3
        for i, line in enumerate(lines):
            assert (line.dxf.start.x, line.dxf.start.y) == pytest.approx(expected[i])
            assert (line.dxf.end.x, line.dxf.end.y) == pytest.approx(expected[(i + 1) % 3])

    zones = detect_zones(load_dxf(result.output_path))
    assert sorted(zone.area for zone in zones.zones) == pytest.approx([3600, 3600])


def test_page_border_and_label_shift_together_with_the_walls(tmp_path, monkeypatch):
    original, shifted = tmp_path / "borders.pdf", tmp_path / "shifted.pdf"
    pdf = FPDF(unit="pt", format=(200, 300))
    for _ in range(2):
        pdf.add_page()
        pdf.rect(45, 60, 80, 50)
        pdf.set_font("Helvetica", size=10)
        pdf.text(55, 85, "Office")
    pdf.output(original)
    with pdfium.PdfDocument(original) as pages:
        page = pages[1]
        page.set_mediabox(20, 30, 220, 330)
        page.close()
        pages.save(shifted)

    monkeypatch.setitem(sys.modules, "fitz", None)
    result = convert_to_dxf(shifted, output_dir=tmp_path)
    assert result.success, result.error
    msp = ezdxf.readfile(result.output_path).modelspace()
    border1, border2 = msp.query("LWPOLYLINE")
    label1, label2 = msp.query("TEXT")
    dx, dy = 200 + PDF_PAGE_GAP - 20, -30
    for (x1, y1), (x2, y2) in zip(border1.get_points("xy"), border2.get_points("xy"), strict=True):
        assert (x2, y2) == pytest.approx((x1 + dx, y1 + dy))
    assert label1.dxf.text == label2.dxf.text == "Office"
    assert (label2.dxf.insert.x, label2.dxf.insert.y) == pytest.approx(
        (label1.dxf.insert.x + dx, label1.dxf.insert.y + dy)
    )
