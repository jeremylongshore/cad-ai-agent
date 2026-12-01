import json

import ezdxf
import pytest

from cad_dxf_agent.cli.main import main


def drawings(directory, partial):
    original, revised = directory / "before.dxf", directory / "after.dxf"
    doc = ezdxf.new()
    line = doc.modelspace().add_line((0, 0), (10, 0))
    doc.saveas(original)
    if partial:
        line.translate(2, 0, 0)
    doc.blocks.new("NEW-FITTING").add_circle((0, 0), 1)
    doc.modelspace().add_blockref("NEW-FITTING", (30, 30))
    doc.saveas(revised)
    return original, revised


@pytest.mark.parametrize("partial", [False, True])
def test_failed_approved_apply_preserves_output_and_inputs(tmp_path, capsys, partial):
    before, after = drawings(tmp_path, partial)
    saved = [p.read_bytes() for p in (before, after)]
    output = tmp_path / "deliverable.dxf"
    output.write_bytes(b"previous successful output")
    assert main(["apply", str(before), str(after), "--approve-all", "--output", str(output)]) == 2
    streams = capsys.readouterr()
    assert "NEW-FITTING" in streams.err
    assert output.read_bytes() == b"previous successful output"
    assert [p.read_bytes() for p in (before, after)] == saved


@pytest.mark.parametrize("partial", [False, True])
def test_bundle_exposes_failure_receipt_and_only_labels_partial_geometry(tmp_path, capsys, partial):
    before, after = drawings(tmp_path, partial)
    out = tmp_path / "report"
    assert main(["bundle", str(before), str(after), "--approve-all", "--output-dir", str(out)]) == 2
    streams = capsys.readouterr()
    assert "NEW-FITTING" in streams.err
    assert not list(out.glob("master.updated.*"))
    metadata = json.loads((out / "run_metadata.json").read_text())
    receipt = json.loads((out / "apply_result.json").read_text())
    assert metadata["failure_count"] == 1 and metadata["success_count"] == int(partial)
    assert metadata["apply_outcome"] == ("partial" if partial else "failed")
    assert any(("NEW-FITTING" in (op["error"] or "")) for op in receipt["applied"])
    if partial:
        candidate = out / metadata["partial_drawing"]
        assert candidate.name.startswith("master.partial.")
        line = ezdxf.readfile(candidate).modelspace().query("LINE").first
        assert tuple(line.dxf.start) == (2, 0, 0)
    else:
        assert metadata["partial_drawing"] is None and not list(out.glob("master.partial.*"))
