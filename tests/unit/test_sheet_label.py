import json
import subprocess
from contextlib import closing
from io import BytesIO

import pypdfium2 as pdfium
import pytest
from fpdf import FPDF
from PIL import Image, ImageChops

from cad_dxf_agent.cli import sheet_label
from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core import pdf_label
from cad_dxf_agent.core.pdf_measure import open_pdf_page
from cad_dxf_agent.core.sheet_manifest import build_manifest


@pytest.fixture
def drawing(tmp_path):
    path = tmp_path / "drawing.pdf"
    pdf = FPDF(unit="pt", format=(200, 240))
    for title in ["A101", "A102"]:
        pdf.add_page()
        pdf.set_font("Helvetica", size=22)
        pdf.text(24, 65, title)
        pdf.rect(18, 28, 10, 9, style="F")
    pdf.output(path)
    return path


def command(source, field="sheet_number", page=1):
    return ["read-label", str(source), "--field", field, "--page", str(page)]


def confirm(path, output, value, field="sheet_number", page=1):
    return main(
        [
            *command(path, field, page),
            "--region",
            "90",
            "70",
            "20",
            "40",
            "--confirm-text",
            value,
            "--output",
            str(output),
        ]
    )


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_suggest_renders_selected_visible_region(drawing, tmp_path, monkeypatch, capsys, rotation):
    path = tmp_path / "cropped.pdf"
    with pdfium.PdfDocument(drawing) as pdf:
        page = pdf[0]
        page.set_cropbox(10, 12, 190, 220)
        page.set_rotation(rotation)
        page.close()
        pdf.save(path)
    with open_pdf_page(path, 1) as (frame, page), closing(page.render(scale=4)) as bitmap:
        full = bitmap.to_pil().convert("L")
    # Locate the non-white printed marks in the visible frame. Compare the engine
    # input to the same region taken from an independent, whole-page render.
    left, top, right, bottom = ImageChops.invert(full).getbbox()
    region = (left // 4 - 1, top // 4 - 1, right // 4 + 2, bottom // 4 + 2)
    expected = full.crop(tuple(x * 4 for x in region))

    def recognize(argv, **kwargs):
        assert argv[1:3] == ["stdin", "stdout"]
        with Image.open(BytesIO(kwargs["input"])) as received:
            assert received.size == expected.size
            assert ImageChops.difference(received, expected).getbbox() is None
        return subprocess.CompletedProcess(argv, 0, b"A1O1\n")

    monkeypatch.setattr(pdf_label.shutil, "which", lambda _: "/usr/bin/tesseract")
    monkeypatch.setattr(pdf_label.subprocess, "run", recognize)
    monkeypatch.setattr(sheet_label, "pick_pdf_points", lambda *_: region)
    assert main(command(path)) == 0
    suggestion = json.loads(capsys.readouterr().out)
    assert suggestion["status"] == "suggested"
    assert suggestion["text"] == "A1O1"
    assert suggestion["frame"] == frame.model_dump()
    sidecar = tmp_path / "suggestion.json"
    sidecar.write_text(json.dumps(suggestion))
    assert main(["manifest", str(path), "--label", str(sidecar)]) == 2


def test_confirmed_values_and_conflicts(drawing, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pdf_label.shutil, "which", lambda _: None)
    assert main([*command(drawing), "--region", "20", "40", "90", "70"]) == 2
    assert "install Tesseract" in capsys.readouterr().err
    original = drawing.read_bytes()
    a, b, c, d = (tmp_path / name for name in ("a", "b", "c", "d"))
    assert confirm(drawing, a, " A101 ") == 0
    assert confirm(drawing, b, "Floor Plan", "sheet_title") == 0
    assert confirm(drawing, c, "A101", page=2) == 0
    assert confirm(drawing, d, "A109") == 0
    assert confirm(drawing, a, "changed") == 2
    assert drawing.read_bytes() == original
    assert (
        main(
            [
                "manifest",
                str(drawing),
                "--label",
                str(a),
                "--label",
                str(b),
                "--label",
                str(c),
                "--label",
                str(a),
                "--json",
                "--output",
                str(tmp_path / "manifest"),
            ]
        )
        == 0
    )
    first, second = json.loads((tmp_path / "manifest").read_text())["sheets"]
    assert first["sheet_number"] == "A101" and first["sheet_title"] == "Floor Plan"
    assert len(first["reviewed_labels"]) == 2
    assert first["reviewed_labels"][0]["region"] == [20, 40, 90, 70]
    assert "missing_sheet_number" not in first["review"]
    assert (
        "duplicate_sheet_number" in first["review"] and "duplicate_sheet_number" in second["review"]
    )
    ambiguous = build_manifest(drawing, label_files=(a, b, d)).sheets[0]
    assert ambiguous.sheet_number is None and "conflicting_sheet_numbers" in ambiguous.review
    assert len(ambiguous.reviewed_labels) == 3


@pytest.mark.parametrize(
    "tamper", ["bounds", "page", "revision", "region", "empty", "status", "dxf"]
)
def test_invalid_labels_never_publish(drawing, tmp_path, tamper):
    record, output = tmp_path / "label", tmp_path / "published"
    assert confirm(drawing, record, "A101") == 0
    data = json.loads(record.read_text())
    if tamper == "bounds":
        data["frame"]["height"] *= 2
    elif tamper == "page":
        data["frame"]["page"] = 10
    elif tamper == "revision":
        drawing.write_bytes(drawing.read_bytes() + b"\n")
    elif tamper == "region":
        data["region"][0] = -1
    elif tamper == "empty":
        data["text"] = "  "
    elif tamper == "status":
        del data["status"]
    else:
        drawing = drawing.rename(drawing.with_suffix(".dxf"))
    record.write_text(json.dumps(data))
    assert main(["manifest", str(drawing), "--label", str(record), "--output", str(output)]) == 2
    assert not output.exists()


@pytest.mark.parametrize("failure", ["empty", "engine", "timeout"])
def test_engine_failure_offers_manual_transcription(drawing, monkeypatch, capsys, failure):
    def run(argv, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired(argv, 30)
        return subprocess.CompletedProcess(argv, int(failure == "engine"), b"")

    monkeypatch.setattr(pdf_label.shutil, "which", lambda _: "/usr/bin/tesseract")
    monkeypatch.setattr(pdf_label.subprocess, "run", run)
    assert main([*command(drawing), "--region", "20", "40", "90", "70"]) == 2
    output = capsys.readouterr()
    assert "--confirm-text" in output.err
    assert not output.out


@pytest.mark.parametrize(
    "extra",
    [
        ["--confirm-text", "A101"],
        ["--output", "proposal.json"],
        ["--region", "0", "0", "nan", "40"],
        ["--region", "4", "4", "4", "8"],
    ],
)
def test_incomplete_or_invalid_review(drawing, capsys, extra):
    assert main([*command(drawing), *extra]) == 2
    assert not capsys.readouterr().out
