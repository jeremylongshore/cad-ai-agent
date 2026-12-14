"""The marked pipe crosses a rotated region with several plausible native targets."""

import hashlib
import json
from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.redline_location import locate_redline

SEED = Path(__file__).parents[1] / "fixtures/revision/footprint"
PDF, DXF = SEED / "piping.pdf", SEED / "piping.dxf"


def review(*flags, pdf=PDF, drawing=DXF):
    return main(["review-redline", str(pdf), str(drawing), *map(str, flags)])


def test_located_candidates_and_registered_approval(tmp_path, capsys):
    before = DXF.read_bytes()
    report = locate_redline(PDF, DXF, 1, 1)
    assert [(t.handle, t.matched_by, t.locked_layer) for t in report.targets] == [
        ("3E", "stroke", False),
        ("3F", "stroke", True),
        ("40", "stroke", False),
        ("41", "insertion_point", False),
    ]
    assert not locate_redline(PDF, DXF, 1, 2).targets
    sidecar, output = tmp_path / "preview.json", tmp_path / "copy.dxf"
    assert (
        review("--page", 1, "--slot", 1, "--registered-handle", "3e", "--save-preview", sidecar)
        == 0
    )
    data = json.loads(sidecar.read_bytes())
    assert data["schema_version"] == 2 and data["registration"] == report.model_dump(mode="json")
    assert data["operation"]["target_handle"] == data["selected_handle"] == "3E"
    capsys.readouterr()
    assert review("--approve", sidecar, "--output", output) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert (
        receipt["preview"] == data
        and receipt["output_sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    )
    actual = ezdxf.readfile(output)
    original = ezdxf.readfile(DXF)
    for layout in original.layouts:
        for old in layout:
            new = actual.entitydb[old.dxf.handle]
            if old.dxf.handle == "3E":
                assert new.dxf.start == (419, 1481, 0) and new.dxf.end == (447, 1523, 0)
            else:
                assert new.dxf.all_existing_dxf_attribs() == old.dxf.all_existing_dxf_attribs()
    assert DXF.read_bytes() == before


@pytest.mark.parametrize(
    ("handle", "reason"),
    [
        ("3F", "protected"),
        ("42", "intersect"),
        ("43", "intersect"),
        ("44", "intersect"),
        ("45", "intersect"),
    ],
)
def test_locked_and_outside_handles_require_review(tmp_path, handle, reason):
    saved = tmp_path / "refused.json"
    assert (
        review("--page", 1, "--slot", 1, "--registered-handle", handle, "--save-preview", saved)
        == 1
    )
    data = json.loads(saved.read_bytes())
    assert data["operation"] is None and reason in " ".join(data["messages"]).lower()
    assert review("--approve", saved, "--output", tmp_path / "refused.dxf") == 2
    assert not (tmp_path / "refused.dxf").exists()


@pytest.mark.parametrize("change", ["corner", "candidate", "selected", "model", "pdf"])
def test_registration_rechecked_against_originals(tmp_path, change):
    saved = tmp_path / "preview.json"
    assert (
        review("--page", 1, "--slot", 1, "--registered-handle", "3E", "--save-preview", saved) == 0
    )
    data = json.loads(saved.read_bytes())
    pdf, native = PDF, DXF
    if change == "corner":
        data["registration"]["model_corners"][0][0] += 1
    elif change == "candidate":
        data["registration"]["targets"].pop()
    elif change == "selected":
        data["selected_handle"] = "40"
    elif change == "model":
        native = tmp_path / "different.dxf"
        native.write_bytes(DXF.read_bytes() + b"\n")
    else:
        pdf = tmp_path / "different.pdf"
        pdf.write_bytes(PDF.read_bytes() + b"\n")
    saved.write_text(json.dumps(data))
    output = tmp_path / "unexpected.dxf"
    assert review("--approve", saved, "--output", output, pdf=pdf, drawing=native) == 2
    assert not output.exists()


def test_unreadable_geometry_preserves_location_and_other_candidates(tmp_path):
    doc = ezdxf.readfile(DXF)
    bad = doc.modelspace().add_circle((425, 1500), radius=10)
    bad.dxf.radius = -10
    path = tmp_path / "damaged.dxf"
    doc.saveas(path)
    report = locate_redline(PDF, path, 1, 1)
    assert report.status == "located" and report.unreadable_target_handles == [bad.dxf.handle]
    assert [t.handle for t in report.targets] == ["3E", "3F", "40", "41"]
