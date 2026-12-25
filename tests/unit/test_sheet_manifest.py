import hashlib
import json
from pathlib import Path

import ezdxf
import pytest
from fpdf import FPDF

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.sheet_manifest import DrawingManifest, build_manifest


def write_pages(path, labels):
    pdf = FPDF()
    for label in labels:
        pdf.add_page()
        pdf.set_font("Helvetica", size=32)
        pdf.text(15, 25, label)
    pdf.output(path)


def test_dxf_native_handles_units_and_revision_evidence(tmp_path):
    path = tmp_path / "sheets.dxf"
    doc = ezdxf.new(units=4)
    model = doc.modelspace()
    line = model.add_line((2, 3), (5, 8))
    block = doc.blocks.new("border")
    paper = doc.layouts.get("Layout1")
    insert = paper.add_blockref(block.name, (0, 0))
    insert.add_attrib("SHEET_NO", "A101")
    insert.add_attrib("REVISION", "1")
    doc.saveas(path)
    manifest = build_manifest(path, "2")
    model_sheet, paper_sheet = manifest.sheets
    assert model_sheet.kind == "model"
    assert model_sheet.bounds == (2, 3, 5, 8)
    assert model_sheet.model_units == "Millimeters"
    assert model_sheet.entity_handles == [line.dxf.handle]
    assert paper_sheet.kind == "paper"
    assert paper_sheet.block_record_handle == paper.layout_key
    assert paper_sheet.sheet_number == "A101"
    assert paper_sheet.revision_candidates == ["1"]
    assert paper_sheet.revision is None
    assert "conflicting_revisions" in paper_sheet.review
    assert manifest.supplied_revision == "2"


def test_missing_units_and_conflicting_numbers(tmp_path):
    path = tmp_path / "conflict.dxf"
    doc = ezdxf.new(units=0)
    block = doc.blocks.new("border")
    for number in ["A1", "A2"]:
        insert = doc.modelspace().add_blockref(block.name, (0, 0))
        insert.add_attrib("SHEET_NUMBER", number)
    doc.saveas(path)
    sheet = build_manifest(path).sheets[0]
    assert sheet.kind == "model"
    assert sheet.sheet_number is None
    assert sheet.sheet_number_candidates == ["A1", "A2"]
    assert set(sheet.review) == {
        "unknown_model_units",
        "conflicting_sheet_numbers",
        "missing_revision",
    }


def test_reorder_duplicate_and_roundtrip(tmp_path, capsys):
    before = tmp_path / "before.pdf"
    after = tmp_path / "after.pdf"
    sidecar = tmp_path / "manifest.json"
    write_pages(before, ["Floor", "Roof"])
    write_pages(after, ["Roof", "Floor", "Floor"])
    original = before.read_bytes()
    assert main(["manifest", str(before), "--json", "--output", str(sidecar)]) == 0
    saved = DrawingManifest.model_validate_json(sidecar.read_text())
    assert saved == build_manifest(before)
    assert json.loads(capsys.readouterr().out) == json.loads(sidecar.read_text())
    assert saved.source_sha256 == hashlib.sha256(original).hexdigest()
    assert before.read_bytes() == original
    floor, roof = (s.visual_sha256 for s in saved.sheets)
    revised = build_manifest(after, "B")
    assert [s.visual_sha256 for s in revised.sheets] == [roof, floor, floor]
    assert [s.page_number for s in revised.sheets] == [1, 2, 3]
    assert ["duplicate_page_appearance" in s.review for s in revised.sheets] == [False, True, True]
    assert revised.sheets[0].revision == "B"
    assert revised.source_sha256 != saved.source_sha256
    assert "uncalibrated_drawing_scale" in revised.sheets[0].review
    assert main(["manifest", str(before), "--revision", "new", "--output", str(sidecar)]) == 2
    assert saved == DrawingManifest.model_validate_json(sidecar.read_text())
    assert main(["manifest", str(before), "--output", str(before)]) == 2
    assert original == before.read_bytes()


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_rotated_visible_crop(tmp_path, rotation):
    import pypdfium2 as pdfium

    source = tmp_path / "input.pdf"
    output = tmp_path / "cropped.pdf"
    write_pages(source, ["Floor"])
    with pdfium.PdfDocument(source) as doc:
        page = doc[0]
        page.set_cropbox(10, 20, 210, 120)
        page.set_rotation(rotation)
        page.close()
        doc.save(output)
    sheet = build_manifest(output).sheets[0]
    assert sheet.kind == "pdf"
    assert sheet.rotation_clockwise == rotation
    assert sheet.bounds == (10, 20, 210, 120)
    assert sheet.user_unit == 1
    a, b, c, d, e, f = sheet.to_display
    x, y = {0: (10, 120), 90: (10, 20), 180: (210, 20), 270: (210, 120)}[rotation]
    assert (a * x + c * y + e, b * x + d * y + f) == (0, 0)


@pytest.mark.parametrize("filename", ["broken.pdf", "broken.dxf", "unknown.dwg", "missing.pdf"])
def test_cli_bad_source_leaves_no_sidecar(tmp_path, capsys, filename):
    path: Path = tmp_path / filename
    if filename != "missing.pdf":
        path.write_bytes(b"unreadable")
    out = tmp_path / "result.json"
    assert main(["manifest", str(path), "--output", str(out)]) == 2
    assert capsys.readouterr().err
    assert not out.exists()


def test_pdf_manifest_guides_missing_reader_to_verified_install(tmp_path, monkeypatch):
    import sys

    from cad_dxf_agent.core.sheet_manifest import ManifestError

    path = tmp_path / "sheet.pdf"
    write_pages(path, ["A-101"])
    monkeypatch.setitem(sys.modules, "pdfplumber", None)
    with pytest.raises(ManifestError) as error:
        build_manifest(path)
    assert 'install -r web/backend/requirements-pillow.txt ".[convert]"' in str(error.value)
    assert "python scripts/verify_pillow.py" in str(error.value)
