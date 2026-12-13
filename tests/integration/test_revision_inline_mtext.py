"""Exercise native formatting-only approvals on serialized revisions."""

import hashlib
import json
from pathlib import Path

import ezdxf
import pytest
from ezdxf.document import Drawing

from cad_dxf_agent.cli.main import main
from cad_dxf_agent.core.comparison.applier import RevisionApplier
from cad_dxf_agent.core.comparison.approval import approve_op, build_initial_approvals, reject_op
from cad_dxf_agent.core.comparison.diff_overlay import write_diff_overlay
from cad_dxf_agent.core.comparison.engine import ComparisonEngine
from cad_dxf_agent.core.comparison.revision_ops import comparison_result_to_ops


def note_file(path, text, *, units=1, base=0.25, version="R2013", linked=False):
    scale = 25.4 if units == 4 else 1
    d = ezdxf.new(version, units=units)
    m = d.modelspace()
    m.add_line((0, 0), (12 * scale, 0))
    if linked:
        e = m.add_mtext_static_columns(["Datum", text], width=12, gutter_width=2, height=16)
    else:
        e = m.add_mtext(text)
    e.dxf.insert = (3 * scale, 4 * scale)
    e.dxf.char_height = base * scale
    d.saveas(path)
    return e.dxf.handle


def note(path):
    return ezdxf.readfile(path).modelspace().query("MTEXT").first


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (r"{\H0.4;FIELD} NOTE", r"{\H0.8;FIELD} NOTE"),
        (r"{\H2x;FIELD} NOTE", r"{\H3x;FIELD} NOTE"),
        (r"{\H2x;FIELD} NOTE", r"{\H2;FIELD} NOTE"),
        (r"Keep \\H2; {\C1;RED} pipe", r"Keep \\H2; {\C5;RED} pipe"),
        ("Long note " * 60 + "FIELD", "Long note " * 60 + r"{\LFIELD\l}"),
    ],
)
def test_format_review_reaches_compare_apply_and_bundle(tmp_path, capsys, before, after):
    m, r = tmp_path / "master.dxf", tmp_path / "revision.dxf"
    handle = note_file(m, before)
    note_file(r, after)
    originals = [f.read_bytes() for f in (m, r)]
    result = ComparisonEngine().compare(m, r)
    (op,) = comparison_result_to_ops(result)
    assert op.target_handle == handle and "inline formatting in column 1" in op.description
    assert any(word in op.description for word in ("height", "color", "underline"))
    assert len(op.description) < 230
    assert op.forward["mtext_columns"] == [after] and op.reverse["mtext_columns"] == [before]
    assert note(m).plain_text() == note(r).plain_text()
    issued, packet = tmp_path / "issued.dxf", tmp_path / "packet"
    args = [str(m), str(r), "--approve-all"]
    assert main(["apply", *args, "--output", str(issued)]) == 1
    assert main(["bundle", *args, "--output-dir", str(packet)]) == 1
    receipt = json.loads((packet / "run_metadata.json").read_text())
    drawing = packet / receipt["output_drawing"]["filename"]
    assert receipt["output_drawing"]["sha256"] == hashlib.sha256(drawing.read_bytes()).hexdigest()
    assert receipt["mtext_content_verification"] == {
        "status": "verified",
        "checks": [
            {
                "op_id": receipt["review"]["operations"][0]["op_id"],
                "handle": handle,
                "entity_type": "MTEXT",
                "field": "mtext_columns",
                "actual": [after],
                "expected": [after],
            }
        ],
    }
    assert "text_height_verification" not in receipt
    for output in (issued, drawing):
        d = ezdxf.readfile(output)
        e = d.entitydb[handle]
        assert (e.text, e.dxf.char_height, e.dxf.insert) == (after, 0.25, (3, 4, 0))
        assert d.modelspace().query("LINE").first.dxf.end == (12, 0, 0)
    assert originals == [f.read_bytes() for f in (m, r)]
    assert [receipt["master_hash"], receipt["revision_hash"]] == [
        hashlib.sha256(b).hexdigest() for b in originals
    ]
    assert "inline formatting" in (packet / "changelog.txt").read_text()
    overlay = tmp_path / "overlay.dxf"
    write_diff_overlay(m, result, overlay)
    for view in (overlay, packet / "diff_overlay.dxf"):
        assert after in {
            e.text for e in ezdxf.readfile(view).modelspace().query('MTEXT[layer=="AI_MODIFIED"]')
        }
    capsys.readouterr()
    assert main(["--json", "dry-run", str(drawing), str(r)]) == 0
    assert json.loads(capsys.readouterr().out)["ops"] == []


@pytest.mark.parametrize("accept_format", [True, False])
def test_independent_approvals_and_reversal(tmp_path, accept_format):
    m, r = tmp_path / "m.dxf", tmp_path / "r.dxf"
    old, new = r"{\H2x;Field} note", r"{\H3x;Field} note"
    handle = note_file(m, old)
    note_file(r, new, base=0.75)
    revised = ezdxf.readfile(r)
    revised.entitydb[handle].translate(1, 2, 0)
    revised.saveas(r)
    ops = comparison_result_to_ops(ComparisonEngine().compare(m, r))
    assert len(ops) == 3
    choices = build_initial_approvals(ops)
    for op in ops:
        (approve_op if ("mtext_columns" in op.forward) == accept_format else reject_op)(
            choices, op.op_id
        )
    doc = ezdxf.readfile(m)
    assert RevisionApplier(doc).apply(ops, choices).failure_count == 0
    out = tmp_path / "out.dxf"
    doc.saveas(out)
    e = note(out)
    assert e.text == (new if accept_format else old)
    assert e.dxf.char_height == (0.25 if accept_format else 0.75)
    assert e.dxf.insert == ((3, 4, 0) if accept_format else (4, 6, 0))
    reverse = [op.model_copy(update={"forward": op.reverse, "reverse": op.forward}) for op in ops]
    assert RevisionApplier(doc).apply(reverse, choices).failure_count == 0
    doc.saveas(out)
    e = note(out)
    assert (e.text, e.dxf.char_height, e.dxf.insert) == (old, 0.25, (3, 4, 0))


def test_mixed_units_preserve_literal_and_relative_runs(tmp_path, capsys):
    m, r = tmp_path / "inch.dxf", tmp_path / "mm.dxf"
    old = r"{\H0.400;FIELD} {\H02x;NOTE} \\H10.16;"
    new = r"{\H10.16;FIELD} {\H2x;NOTE} \\H10.16;"
    note_file(m, old)
    note_file(r, new, units=4)
    assert main(["--json", "dry-run", str(m), str(r)]) == 0
    assert not json.loads(capsys.readouterr().out)["ops"]
    note_file(r, new.replace("10.16;FIELD", "20.32;FIELD"), units=4)
    out = tmp_path / "issued.dxf"
    assert main(["apply", str(m), str(r), "--approve-all", "--output", str(out)]) == 1
    assert note(out).text == r"{\H0.8;FIELD} {\H2x;NOTE} \\H10.16;"
    assert main(["dry-run", str(out), str(r)]) == 0


@pytest.mark.parametrize(
    ("master_version", "revision_version"),
    [
        ("R2013", "R2013"),
        ("R2013", "R2018"),
        ("R2018", "R2013"),
        ("R2018", "R2018"),
    ],
)
def test_change_second_column_across_storage_versions(tmp_path, master_version, revision_version):
    m, r = tmp_path / "m.dxf", tmp_path / "r.dxf"
    before, after = r"{\C2;Column} \\N", r"{\C3;Column} \\N"
    handle = note_file(m, before, version=master_version, linked=True)
    note_file(r, before, version=revision_version, linked=True)
    assert main(["dry-run", str(m), str(r)]) == 0
    note_file(r, after, version=revision_version, linked=True)
    (op,) = comparison_result_to_ops(ComparisonEngine().compare(m, r))
    assert "column 2" in op.description
    packet = tmp_path / "packet"
    assert main(["bundle", str(m), str(r), "--approve-all", "--output-dir", str(packet)]) == 1
    receipt = json.loads((packet / "run_metadata.json").read_text())
    out = note(packet / receipt["output_drawing"]["filename"])
    assert out.dxf.handle == handle and out.columns.count == 2
    assert out.all_columns_raw_content() == note(r).all_columns_raw_content()
    assert len(out.columns.linked_columns) == len(note(m).columns.linked_columns)
    assert receipt["mtext_content_verification"]["status"] == "verified"


def test_coincident_format_variants_pair_after_reorder(tmp_path):
    paths = [tmp_path / "before.dxf", tmp_path / "after.dxf"]
    for path, colors in zip(paths, [(1, 2), (2, 1)], strict=True):
        d = ezdxf.new()
        for color in colors:
            d.modelspace().add_mtext(rf"{{\C{color};FIELD}} NOTE")
        d.saveas(path)
    assert main(["dry-run", *map(str, paths)]) == 0


def test_changed_word_and_run_verified_together(tmp_path):
    m, r, out = tmp_path / "old.dxf", tmp_path / "new.dxf", tmp_path / "packet"
    note_file(m, r"{\H0.4;TAG} NOTE")
    note_file(r, r"{\H0.8;TAGS} NOTE")
    assert main(["bundle", str(m), str(r), "--approve-all", "--output-dir", str(out)]) == 1
    receipt = json.loads((out / "run_metadata.json").read_text())
    assert receipt["success_count"] == 1
    assert receipt["mtext_content_verification"]["checks"][0]["actual"] == [note(r).text]


def test_corrupt_serialized_run_is_withheld(tmp_path, monkeypatch, capsys):
    m, r, out, packet = [tmp_path / n for n in ("old.dxf", "new.dxf", "issued.dxf", "packet")]
    old, new = r"{\H0.4;FIELD} NOTE", r"{\H0.8;FIELD} NOTE"
    note_file(m, old)
    note_file(r, new)
    out.write_bytes(m.read_bytes())
    save = Drawing.saveas

    def corrupt(doc, filename, *args, **kwargs):
        save(doc, filename, *args, **kwargs)
        if Path(filename).name == "drawing.dxf" or Path(filename).name.startswith(
            "master.updated."
        ):
            drawing = ezdxf.readfile(filename)
            drawing.modelspace().query("MTEXT").first.text = old
            save(drawing, filename)

    monkeypatch.setattr(Drawing, "saveas", corrupt)
    args = [str(m), str(r), "--approve-all"]
    assert main(["apply", *args, "--output", str(out)]) == 2
    assert "different native column content" in capsys.readouterr().err
    assert out.read_bytes() == m.read_bytes()
    assert main(["bundle", *args, "--output-dir", str(packet)]) == 2
    receipt = json.loads((packet / "run_metadata.json").read_text())
    assert receipt["output_drawing"] is None and receipt["apply_outcome"] == "failed"
    assert receipt["failure_count"] == 1 and receipt["success_count"] == 0
    (check,) = receipt["mtext_content_verification"]["checks"]
    assert (check["actual"], check["expected"]) == ([old], [new])


def test_mismatched_column_layout_preserves_existing_delivery(tmp_path):
    master, revision, issued = (tmp_path / f"{n}.dxf" for n in ("master", "revision", "issued"))
    note_file(master, "Datum Field")
    note_file(revision, r"{\LField\l}", version="R2018", linked=True)
    assert note(master).all_columns_plain_text() == note(revision).all_columns_plain_text()
    issued.write_bytes(master.read_bytes())
    assert (
        main(["apply", str(master), str(revision), "--approve-all", "--output", str(issued)]) == 2
    )
    assert issued.read_bytes() == master.read_bytes()
    packet = tmp_path / "packet"
    assert (
        main(["bundle", str(master), str(revision), "--approve-all", "--output-dir", str(packet)])
        == 2
    )
    receipt = json.loads((packet / "apply_result.json").read_text())
    assert "incompatible column layouts" in receipt["applied"][0]["error"]
