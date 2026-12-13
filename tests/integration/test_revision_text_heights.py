"""Measure approved text heights in reopened drawings and exercise failed serialization."""

import hashlib
import json
import math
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

WORDS = r"{\H2x;Verify} {\H0.4;datum}"
CHANGED = WORDS.replace("Verify", "Verify new")


def source_pair(tmp_path, version="R2010", combined=False):
    master, revision = tmp_path / "master.dxf", tmp_path / "revision.dxf"
    doc = ezdxf.new(version, units=1)
    model = doc.modelspace()
    doc.styles.new("SURVEY", dxfattribs={"font": "txt", "height": 0.3})
    model.add_line((0, 0), (10, 0))
    tx = model.add_text(
        "SURVEY", dxfattribs={"height": 0.125, "insert": (2, 4, 1), "style": "SURVEY"}
    )
    mt = None
    if version != "R12":
        mt = model.add_mtext(
            WORDS, dxfattribs={"char_height": 0.25, "insert": (8, 5, 3), "style": "SURVEY"}
        )
    doc.saveas(master)
    tx.dxf.height = 0.5
    if mt is not None:
        mt.dxf.char_height = 0.75
    if combined:
        tx.dxf.text = "SURVEYS"
        tx.translate(0.25, 0, 1)
        if mt is not None:
            mt.text = CHANGED
            mt.translate(0, 0.25, 1)
    doc.saveas(revision)
    return master, revision


@pytest.mark.parametrize(
    ("version", "combined"), [("R12", False), ("R2000", False), ("R2010", True), ("R2018", False)]
)
def test_delivered_native_height_and_style(tmp_path, version, combined):
    master, revision = source_pair(tmp_path, version, combined)
    original = [p.read_bytes() for p in (master, revision)]
    drawing, packet = tmp_path / "issued.dxf", tmp_path / "packet"
    args = [str(master), str(revision), "--approve-all"]
    assert main(["apply", *args, "--output", str(drawing)]) == 1
    assert main(["bundle", *args, "--output-dir", str(packet)]) == 1
    meta = json.loads((packet / "run_metadata.json").read_text())
    expected = ezdxf.readfile(revision)
    bundle = packet / meta["output_drawing"]["filename"]
    assert hashlib.sha256(bundle.read_bytes()).hexdigest() == meta["output_drawing"]["sha256"]
    assert meta["failure_count"] == 0
    verified = meta["text_height_verification"]
    assert verified["status"] == "verified"
    assert {c["field"] for c in verified["checks"]} == (
        {"height"} if version == "R12" else {"height", "char_height"}
    )
    for path in (drawing, bundle):
        reopened = ezdxf.readfile(path)
        assert len(reopened.modelspace()) == len(expected.modelspace())
        assert reopened.styles.get("SURVEY").dxf.height == expected.styles.get("SURVEY").dxf.height
        for e in expected.modelspace():
            saved = reopened.entitydb[e.dxf.handle]
            if e.dxftype() == "LINE":
                assert (saved.dxf.start, saved.dxf.end) == (e.dxf.start, e.dxf.end)
            else:
                assert saved.dxf.style == e.dxf.style and saved.dxf.insert == e.dxf.insert
                if e.dxftype() == "TEXT":
                    assert (saved.dxf.height, saved.dxf.text) == (e.dxf.height, e.dxf.text)
                else:
                    assert (saved.dxf.char_height, saved.text) == (e.dxf.char_height, e.text)
        for c in verified["checks"]:
            assert (
                c["expected"]
                == c["actual"]
                == getattr(reopened.entitydb[c["handle"]].dxf, c["field"])
            )
    assert original == [p.read_bytes() for p in (master, revision)]
    assert [meta["master_hash"], meta["revision_hash"]] == [
        hashlib.sha256(b).hexdigest() for b in original
    ]
    result = ComparisonEngine().compare(master, revision)
    snapshot = tmp_path / "snap.dxf"
    write_diff_overlay(master, result, snapshot)
    for overlay in (snapshot, packet / "diff_overlay.dxf"):
        doc = ezdxf.readfile(overlay)
        for kind, field, value in (("TEXT", "height", 0.5), ("MTEXT", "char_height", 0.75)):
            if version == "R12" and kind == "MTEXT":
                continue
            heights = {
                getattr(e.dxf, field)
                for e in doc.modelspace().query(f'{kind}[layer=="AI_MODIFIED"]')
            }
            assert value in heights


@pytest.mark.parametrize("keep_height", [True, False])
def test_height_and_wording_have_independent_reversible_decisions(tmp_path, keep_height):
    master, revision = source_pair(tmp_path, combined=True)
    ops = comparison_result_to_ops(ComparisonEngine().compare(master, revision))
    assert len(ops) == 6
    choices = build_initial_approvals(ops)
    for op in ops:
        height = op.forward.keys() in ({"height"}, {"char_height"})
        (approve_op if height == keep_height else reject_op)(choices, op.op_id)
    doc = ezdxf.readfile(master)
    assert RevisionApplier(doc).apply(ops, choices).failure_count == 0
    out = tmp_path / "issued.dxf"
    doc.saveas(out)
    actual = ezdxf.readfile(out)
    mt = actual.modelspace().query("MTEXT").first
    assert mt.dxf.char_height == (0.75 if keep_height else 0.25)
    assert mt.text == (WORDS if keep_height else CHANGED)
    assert mt.dxf.insert == ((8, 5, 3) if keep_height else (8, 5.25, 4))
    reversed_ops = [
        op.model_copy(update={"forward": op.reverse, "reverse": op.forward}) for op in ops
    ]
    assert RevisionApplier(doc).apply(reversed_ops, choices).failure_count == 0
    mt = doc.modelspace().query("MTEXT").first
    assert (mt.dxf.char_height, mt.text, mt.dxf.insert) == (0.25, WORDS, (8, 5, 3))


def test_equivalent_registered_metric_and_mixed_unit_edit(tmp_path, capsys):
    paths = [tmp_path / f"{n}.dxf" for n in ("issued", "survey")]
    for path, scale in zip(paths, (1, 25.4), strict=True):
        doc = ezdxf.new(units=1 if scale == 1 else 4)
        doc.modelspace().add_line((0, 0), (10 * scale, 0))
        doc.modelspace().add_text(
            "TAG", dxfattribs={"insert": (2 * scale, 0), "height": 0.125 * scale}
        )
        doc.modelspace().add_mtext(
            "NOTE", dxfattribs={"insert": (6 * scale, 0), "char_height": 0.25 * scale}
        )
        doc.saveas(path)
    assert main(["--json", "dry-run", *map(str, paths)]) == 0
    assert json.loads(capsys.readouterr().out)["ops"] == []
    doc = ezdxf.readfile(paths[1])
    mt = doc.modelspace().query("MTEXT").first
    mt.dxf.char_height = 19.05
    mt.text = r"{\H10.161234;NOTES} {\H2x;recorded} \\H2;"
    doc.saveas(paths[1])
    issued = tmp_path / "updated.dxf"
    assert main(["apply", *map(str, paths), "--approve-all", "--output", str(issued)]) == 1
    mt = ezdxf.readfile(issued).modelspace().query("MTEXT").first
    assert mt.dxf.char_height == pytest.approx(0.75)
    assert mt.text == rf"{{\H{10.161234 / 25.4:.15g};NOTES}} {{\H2x;recorded}} \\H2;"


def test_duplicate_labels_reordered_by_native_height(tmp_path, capsys):
    paths = [tmp_path / "a.dxf", tmp_path / "b.dxf"]
    for path, heights in zip(paths, [(0.25, 1), (1, 0.25)], strict=True):
        doc = ezdxf.new()
        for h in heights:
            doc.modelspace().add_text("TAG", dxfattribs={"height": h})
        doc.saveas(path)
    assert main(["--json", "dry-run", *map(str, paths)]) == 0
    assert json.loads(capsys.readouterr().out)["ops"] == []


@pytest.mark.parametrize("bad", [0, -1, math.inf, math.nan])
def test_invalid_base_height_preserves_prior_native_value(tmp_path, bad):
    master, rev = source_pair(tmp_path)
    ops = comparison_result_to_ops(ComparisonEngine().compare(master, rev))
    doc = ezdxf.readfile(master)
    for op in ops:
        field = next(iter(op.forward))
        invalid = op.model_copy(update={"forward": {field: bad}})
        choices = build_initial_approvals([invalid])
        approve_op(choices, invalid.op_id)
        result = RevisionApplier(doc).apply([invalid], choices)
        assert result.failure_count == 1 and "finite positive" in result.applied[0].error
        assert getattr(doc.entitydb[op.target_handle].dxf, field) == op.reverse[field]


def test_postsave_discrepancy_withholds_entire_drawing_and_records_failure(
    tmp_path, monkeypatch, capsys
):
    master, revision = source_pair(tmp_path, combined=True)
    out, packet = tmp_path / "issued.dxf", tmp_path / "packet"
    out.write_bytes(master.read_bytes())
    save = Drawing.saveas

    def change_saved_height(doc, filename, *args, **kwargs):
        save(doc, filename, *args, **kwargs)
        name = Path(filename).name
        if name.startswith("master.updated.") or (
            name == "drawing.dxf"
            and not any(e.dxf.layer.startswith("AI_") for e in doc.modelspace())
        ):
            altered = ezdxf.readfile(filename)
            altered.modelspace().query("MTEXT").first.dxf.char_height = 0.1
            save(altered, filename)

    monkeypatch.setattr(Drawing, "saveas", change_saved_height)
    args = [str(master), str(revision), "--approve-all"]
    assert main(["apply", *args, "--output", str(out)]) == 2
    assert out.read_bytes() == master.read_bytes()
    assert "reopened as 0.1" in capsys.readouterr().err
    assert main(["bundle", *args, "--output-dir", str(packet)]) == 2
    receipt = json.loads((packet / "run_metadata.json").read_text())
    assert receipt["apply_outcome"] == "failed" and receipt["success_count"] == 0
    assert receipt["failure_count"] == 6 and receipt["output_drawing"] is None
    assert not list(packet.glob("master.*.dxf"))
    check = receipt["text_height_verification"]
    assert check["status"] == "failed" and "reopened as 0.1" in check["error"]
    assert not any(
        a["success"] for a in json.loads((packet / "apply_result.json").read_text())["applied"]
    )


def test_linked_column_wording_and_height_round_trip(tmp_path):
    master, revision, output = (tmp_path / f"{n}.dxf" for n in ("master", "revision", "issued"))
    doc = ezdxf.new("R2013")
    doc.modelspace().add_mtext_static_columns(
        ["Datum", "Unit"], width=12, gutter_width=2, height=16
    )
    doc.saveas(master)
    doc = ezdxf.readfile(master)
    note = doc.modelspace().query("MTEXT").first
    note.dxf.char_height *= 2
    note.columns.linked_columns[0].text = r"{\H2x;Units}"
    doc.saveas(revision)
    assert (
        main(["apply", str(master), str(revision), "--approve-all", "--output", str(output)]) == 1
    )
    saved = ezdxf.readfile(output).modelspace().query("MTEXT").first
    expected = ezdxf.readfile(revision).modelspace().query("MTEXT").first
    assert saved.dxf.char_height == expected.dxf.char_height
    assert saved.all_columns_raw_content() == expected.all_columns_raw_content()
