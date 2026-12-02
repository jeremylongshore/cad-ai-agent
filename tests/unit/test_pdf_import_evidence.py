from __future__ import annotations

import json
import sys

import ezdxf
import pytest
from fpdf import FPDF
from PIL import Image

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.converter import convert_to_dxf


@pytest.fixture
def sheets(tmp_path):
    pdf = FPDF(unit="pt", format=(200, 300))
    logo = Image.new("RGB", (1000, 1000), "navy")
    pdf.add_page()
    pdf.line(10, 10, 110, 20)
    pdf.add_page()  # the same large bitmap painted twice in a small area
    pdf.line(10, 20, 50, 20)
    pdf.image(logo, 10, 10, 20, 30)
    pdf.image(logo, 10, 10, 20, 30)
    pdf.add_page()
    pdf.image(logo, 0, 0, 200, 300)
    pdf.add_page()
    pdf.image(logo, 0, 0, 200, 300)
    for y in range(60):
        pdf.line(10, 10 + y, 110, 10 + y)
    pdf.ellipse(30, 90, 20, 30)
    pdf.add_page()
    output = tmp_path / "review.pdf"
    pdf.output(output)
    return output


def test_default_converter_reports_omissions_and_refuses_whole_plan_quantity(
    sheets, tmp_path, monkeypatch, capsys
):
    monkeypatch.setitem(sys.modules, "fitz", None)
    result = convert_to_dxf(sheets, tmp_path)
    assert result.success, result.error
    pages = [p.report() for p in result.classifications]
    assert [p["type"] for p in pages] == [
        "vector_layout",
        "vector_layout",
        "raster_scanned",
        "mixed",
        "empty",
    ]
    assert pages[0]["imported_geometry"] == 1
    assert pages[1]["images"] == 2
    assert pages[1]["image_area_ratio"] == pytest.approx(0.01)
    assert pages[2]["image_area_ratio"] == pytest.approx(1)
    assert pages[2]["imported_geometry"] == 0
    assert "No measurable" in " ".join(pages[2]["review"])
    assert pages[3]["dropped_curves"] > 0
    assert pages[3]["imported_geometry"] == 60
    assert pages[3]["confidence"] == "limited"
    assert main(["inspect-import", str(sheets), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["pages"] == pages
    for option in ["--json", "--csv"]:
        assert main(["takeoff", str(result.output_path), option]) == 2
        output = capsys.readouterr()
        assert "partial" in output.err
        assert not output.out


def test_complete_straight_lines_retain_native_takeoff(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "fitz", None)
    pdf = FPDF()
    pdf.add_page()
    pdf.line(10, 10, 20, 20)
    path = tmp_path / "vector.pdf"
    pdf.output(path)
    result = convert_to_dxf(path, tmp_path)
    assert result.success
    assert main(["takeoff", str(result.output_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["entity_count"] == 1


def test_dwg_inspection_separates_backend_availability_and_fidelity(tmp_path, monkeypatch, capsys):
    from ezdxf.addons import odafc

    dwg = tmp_path / "sample.dwg"
    dwg.write_bytes(b"fixture for mocked ODA adapter")
    monkeypatch.setattr(odafc, "is_installed", lambda: False)
    assert main(["inspect-import", str(dwg), "--json"]) == 2
    missing = json.loads(capsys.readouterr().out)
    assert missing["backend_available"] is False and missing["fidelity"] == "not_assessed"
    monkeypatch.setattr(odafc, "is_installed", lambda: True)
    monkeypatch.setattr(odafc, "readfile", lambda _: ezdxf.new())
    assert main(["inspect-import", str(dwg), "--json"]) == 0
    present = json.loads(capsys.readouterr().out)
    assert present["backend_available"] is True and present["fidelity"] == "unverified"
    assert list(tmp_path.iterdir()) == [dwg]
