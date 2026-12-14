"""Cross-check plotted baseline controls and comment corners against the native grid."""

import hashlib
import json
from pathlib import Path

import ezdxf
import numpy as np
import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.redline_location import locate_redline

SEED = Path(__file__).parents[1] / "fixtures/revision/registration"
PDF, DXF = SEED / "grid.pdf", SEED / "grid.dxf"
CORNERS = [[430, 1480], [400, 1500], [420, 1530], [450, 1510]]


def test_cli_maps_cropped_rotated_form_text_to_native_grid(tmp_path, capsys):
    output = tmp_path / "located.json"
    args = [
        "locate-redline",
        str(PDF),
        str(DXF),
        "--page",
        "1",
        "--slot",
        "1",
        "--save-report",
        str(output),
    ]
    assert main(args) == 0
    report = json.loads(output.read_bytes())
    assert json.loads(capsys.readouterr().out) == report
    assert report["frame"]["source_sha256"] == hashlib.sha256(PDF.read_bytes()).hexdigest()
    assert report["drawing_sha256"] == hashlib.sha256(DXF.read_bytes()).hexdigest()
    assert report["markup"]["region"] == [60, 80, 70, 90]
    assert report["model_unit"] == "millimeters" and report["model_corners"] == CORNERS
    assert report["duplicate_labels"] == ["OFFICE"]
    assert report["max_held_out_error_page_units"] < 1e-8
    doc = ezdxf.readfile(DXF)
    for control in report["controls"]:
        ent = doc.entitydb[control["handle"]]
        assert ent.get_layout().name == "Model" and ent.dxf.text == control["label"]
        assert tuple(ent.dxf.insert)[:2] == tuple(control["model_xy"])
    assert {p["label"] for p in report["controls"]} == {
        "Column A1",
        "Column A4",
        "Column C1",
        "Column C4",
    }
    assert main(args) == 2
    assert json.loads(output.read_bytes()) == report


def test_partial_extrapolation_and_unknown_slot(tmp_path, capsys):
    report = locate_redline(PDF, DXF, 1, 2)
    assert report.status == "needs_review" and report.model_corners is None
    assert len(report.controls) == 4 and "enclosed" in report.message
    assert main(["locate-redline", str(PDF), str(DXF), "--page", "1", "--slot", "3"]) == 2
    assert "no review markup" in capsys.readouterr().err


@pytest.mark.parametrize(
    "case",
    ["missing", "duplicate", "hidden", "right-aligned", "disagree", "reflected", "collinear"],
)
def test_changed_native_controls_abstain(tmp_path, case):
    doc = ezdxf.readfile(DXF)
    m = doc.modelspace()
    label = doc.entitydb["32"]
    if case == "missing":
        m.delete_entity(label)
    elif case == "duplicate":
        m.add_text(label.dxf.text, dxfattribs={"insert": (21, 30)})
    elif case == "hidden":
        doc.layers.new("hidden").off()
        label.dxf.layer = "hidden"
    elif case == "right-aligned":
        label.dxf.halign = 2
        label.dxf.align_point = label.dxf.insert
    elif case == "disagree":
        label.dxf.insert += (60, 0, 0)
    else:
        for text in m.query("TEXT"):
            x, y, z = text.dxf.insert
            text.dxf.insert = (x, 0 if case == "collinear" else -y, z)
    path = tmp_path / "changed.dxf"
    doc.saveas(path)
    report = locate_redline(PDF, path, 1, 1)
    assert report.status == "needs_review" and report.model_corners is None
    assert report.drawing_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    if case == "duplicate":
        assert "Column A4" in report.duplicate_labels
    if case == "disagree":
        # Independent fit leaving out each control, in displayed page units.
        points = np.array([c.model_xy for c in report.controls])
        model = points[:, 0] + 1j * points[:, 1]
        points = np.array([c.page_xy for c in report.controls])
        page = points[:, 0] - 1j * points[:, 1]
        mat = np.column_stack((model, np.ones(len(points))))
        errors = []
        for i in range(len(points)):
            keep = np.arange(len(points)) != i
            coeffs = np.linalg.lstsq(mat[keep], page[keep], rcond=None)[0]
            errors.append(abs(mat[i] @ coeffs - page[i]))
        assert report.max_held_out_error_page_units == pytest.approx(max(errors))


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_model_footprint_is_invariant_to_page_rotation(tmp_path, rotation):
    source = PDF.read_bytes()
    marker = b"/Rotate 90 /"
    assert source.count(marker) == 1
    pdf = tmp_path / "orientation.pdf"
    # Keep the object byte lengths and xref offsets intact.
    pdf.write_bytes(source.replace(marker, f"/Rotate {rotation:03d}/".encode()))
    report = locate_redline(pdf, DXF, 1, 1)
    assert report.status == "located"
    assert {tuple(round(n, 6) for n in corner) for corner in report.model_corners} == {
        tuple(c) for c in CORNERS
    }
