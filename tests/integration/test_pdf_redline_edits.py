import hashlib
import json
from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.cli.analyze import main

SEED = Path(__file__).parents[1] / "fixtures/revision/redline"
PDF = SEED / "comments.pdf"
DXF = SEED / "issued.dxf"


def review(*args, pdf=PDF, drawing=DXF):
    return main(["review-redline", str(pdf), str(drawing), *map(str, args)])


@pytest.mark.parametrize(
    ("slot", "handle", "kind"),
    [
        (1, None, "edit_text"),
        (2, "39", "edit_text"),
        (3, None, "move_entity"),
        (4, None, "add_line"),
    ],
)
def test_approved_edit_reopens_on_native_target(tmp_path, capsys, slot, handle, kind):
    preview = tmp_path / "proposal.json"
    original = DXF.read_bytes()
    options = ["--handle", handle] if handle else []
    assert review("--page", 2, "--slot", slot, *options, "--save-preview", preview) == 0
    proposed = json.loads(preview.read_bytes())
    assert json.loads(capsys.readouterr().out) == proposed
    assert proposed["status"] == "ready" and proposed["operation"]["op_type"] == kind
    assert proposed["drawing_sha256"] == hashlib.sha256(original).hexdigest()
    assert proposed["frame"]["source_sha256"] == hashlib.sha256(PDF.read_bytes()).hexdigest()
    assert proposed["markup"]["region"] and proposed["frame"]["page"] == 2
    output = tmp_path / "issued copy.dxf"
    assert review("--approve", preview, "--output", output) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["preview"] == proposed
    assert receipt["output_sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    doc = ezdxf.readfile(output)
    target = doc.entitydb[receipt["affected_handle"]]
    if slot == 1:
        assert target.dxf.handle == "32" and target.dxf.text == "ARCHIVE"
    if slot == 2:
        assert target.get_layout().name == "Detail" and target.dxf.text == "VENT"
        assert doc.entitydb["33"].dxf.text == "TAG"
    if slot == 3:
        assert (tuple(target.dxf.start), tuple(target.dxf.end)) == ((8, -3, 0), (48, -3, 0))
    if slot == 4:
        assert target.dxf.layer == "Plan"
        assert (tuple(target.dxf.start), tuple(target.dxf.end)) == ((5, 5, 0), (25, 15, 0))
    assert DXF.read_bytes() == original
    previous = output.read_bytes()
    assert review("--approve", preview, "--output", output) == 2
    assert output.read_bytes() == previous


@pytest.mark.parametrize(
    ("slot", "phrase"),
    [
        (2, "Select"),
        (5, "protected"),
        (6, "manually"),
        (7, "rectangle"),
        (8, "no editable label"),
        (9, "protected"),
    ],
)
def test_unresolved_has_no_operation_or_copy(tmp_path, slot, phrase):
    saved = tmp_path / "needs-review.json"
    assert review("--page", 2, "--slot", slot, "--save-preview", saved) == 1
    data = json.loads(saved.read_bytes())
    assert data["status"] == "needs_review" and data["operation"] is None
    assert phrase in " ".join(data["messages"])
    if slot == 2:
        assert {t["handle"] for t in data["candidates"]} == {"33", "39"}
    output = tmp_path / "copy.dxf"
    assert review("--approve", saved, "--output", output) == 2
    assert not output.exists()


@pytest.mark.parametrize(
    "change", ["params", "pdf", "drawing", "slot", "layer", "source box", "extra"]
)
def test_replay_rejects_stale_or_tampered_evidence(tmp_path, change):
    saved = tmp_path / "ready.json"
    pdf, drawing = tmp_path / "issued.pdf", tmp_path / "issued.dxf"
    pdf.write_bytes(PDF.read_bytes())
    drawing.write_bytes(DXF.read_bytes())
    assert review("--page", 2, "--slot", 1, "--save-preview", saved) == 0
    data = json.loads(saved.read_bytes())
    if change == "params":
        data["operation"]["params"]["new_text"] = "tampered"
    elif change == "pdf":
        pdf.write_bytes(pdf.read_bytes() + b"\n")
    elif change == "drawing":
        drawing.write_bytes(drawing.read_bytes() + b"\n")
    elif change == "slot":
        data["markup"]["slot"] = 3
    elif change == "layer":
        data["candidates"][0]["layer"] = "changed"
    elif change == "source box":
        data["markup"]["region"][0] += 1
    else:
        data["unverified_field"] = True
    saved.write_text(json.dumps(data))
    output = tmp_path / "bad.dxf"
    assert review("--approve", saved, "--output", output, pdf=pdf, drawing=drawing) == 2
    assert not output.exists()
