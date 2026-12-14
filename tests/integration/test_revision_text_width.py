"""Review native text factors and wrapping dimensions and measure issued drawings."""

import hashlib
import json
import math
from pathlib import Path

import ezdxf
import pytest
from ezdxf.document import Drawing
from ezdxf.enums import TextEntityAlignment

from cad_dxf_agent.cli.main import main
from cad_dxf_agent.core.comparison.applier import RevisionApplier
from cad_dxf_agent.core.comparison.approval import approve_op, build_initial_approvals, reject_op
from cad_dxf_agent.core.comparison.diff_overlay import write_diff_overlay
from cad_dxf_agent.core.comparison.engine import ComparisonEngine
from cad_dxf_agent.core.comparison.revision_ops import comparison_result_to_ops


def draw(path, factor=None, wrap=None, *, units=1, version="R2013", align=TextEntityAlignment.LEFT):
    d = ezdxf.new(version, units=units)
    k = 25.4 if units == 4 else 1
    m = d.modelspace()
    m.add_line((0, 0), (18 * k, 0))
    d.styles.new("ROAD", dxfattribs={"width": 1.1})
    t = m.add_text("TAG", dxfattribs={"height": 0.25 * k, "style": "ROAD"})
    t.set_placement((2 * k, 3 * k, 0), (9 * k, 3 * k, 0), align=align)
    if factor is not None:
        t.dxf.width = factor
    if version != "R12":
        note = m.add_mtext(
            r"{\LVerify\l} the benchmark",
            dxfattribs={"char_height": 0.3 * k, "insert": (4 * k, 8 * k, 0)},
        )
        if wrap is not None:
            note.dxf.width = wrap * k
    d.saveas(path)


def ops_for(m, r):
    return comparison_result_to_ops(ComparisonEngine().compare(m, r))


@pytest.mark.parametrize(
    "align", [TextEntityAlignment.LEFT, TextEntityAlignment.FIT, TextEntityAlignment.ALIGNED]
)
@pytest.mark.parametrize("version", ["R12", "R2018"])
def test_native_width_defaults_overlay_and_delivery(tmp_path, version, align):
    m, r, out, packet = (
        tmp_path / n for n in ("master.dxf", "revision.dxf", "issued.dxf", "packet")
    )
    draw(m, version=version, align=align)
    draw(r, 0.75, 8, version=version, align=align)
    original = [p.read_bytes() for p in (m, r)]
    ops = ops_for(m, r)
    assert len(ops) == (1 if version == "R12" else 2)
    assert any("width factor from 1 to 0.75" in op.description for op in ops)
    if version != "R12":
        assert any("no wrap to 8 drawing units" in op.description for op in ops)
    args = [str(m), str(r), "--approve-all"]
    assert main(["apply", *args, "--output", str(out)]) == 1
    assert main(["bundle", *args, "--output-dir", str(packet)]) == 1
    meta = json.loads((packet / "run_metadata.json").read_text())
    expected = ezdxf.readfile(r)
    native = packet / meta["output_drawing"]["filename"]
    assert hashlib.sha256(native.read_bytes()).hexdigest() == meta["output_drawing"]["sha256"]
    v = meta["text_width_verification"]
    assert v["status"] == "verified" and len(v["checks"]) == len(ops)
    assert all(c["expected"] == c["actual"] for c in v["checks"])
    for drawing in (out, native):
        issued = ezdxf.readfile(drawing)
        assert issued.styles.get("ROAD").dxf.width == 1.1
        for e in expected.modelspace():
            a = issued.entitydb[e.dxf.handle]
            if e.dxftype() == "TEXT":
                assert a.get_placement() == e.get_placement()
                assert (a.dxf.width, a.dxf.height, a.dxf.text, a.dxf.style) == (
                    0.75,
                    0.25,
                    "TAG",
                    "ROAD",
                )
            elif e.dxftype() == "MTEXT":
                assert (a.dxf.width, a.dxf.char_height, a.text, a.dxf.insert) == (
                    8,
                    0.3,
                    e.text,
                    e.dxf.insert,
                )
            else:
                assert (a.dxf.start, a.dxf.end) == (e.dxf.start, e.dxf.end)
    overlay = tmp_path / "snapshot.dxf"
    write_diff_overlay(m, ComparisonEngine().compare(m, r), overlay)
    for path in (overlay, packet / "diff_overlay.dxf"):
        model = ezdxf.readfile(path).modelspace()
        assert 0.75 in {e.dxf.width for e in model.query('TEXT[layer=="AI_MODIFIED"]')}
        if version != "R12":
            assert 8 in {e.dxf.width for e in model.query('MTEXT[layer=="AI_MODIFIED"]')}
    assert [p.read_bytes() for p in (m, r)] == original
    assert [hashlib.sha256(b).hexdigest() for b in original] == [
        meta["master_hash"],
        meta["revision_hash"],
    ]
    assert main(["dry-run", str(native), str(r)]) == 0


def test_equivalent_units_and_transition_to_no_wrap(tmp_path):
    m, r = tmp_path / "inch.dxf", tmp_path / "metric.dxf"
    draw(m, 1, 4)
    draw(r, 1, 4, units=4)
    assert not ops_for(m, r)
    draw(r, 0.75, 0, units=4)
    ops = ops_for(m, r)
    assert any("4 drawing units to no wrap" in op.description for op in ops)
    out = tmp_path / "issued.dxf"
    assert main(["apply", str(m), str(r), "--approve-all", "--output", str(out)]) == 1
    assert not ops_for(out, r)
    d = ezdxf.readfile(out)
    assert d.modelspace().query("TEXT").first.dxf.width == 0.75
    assert d.modelspace().query("MTEXT").first.dxf.width == 0


@pytest.mark.parametrize("accept_width", [True, False])
def test_move_wording_and_width_decisions_replay_independently(tmp_path, accept_width):
    m, r = tmp_path / "master.dxf", tmp_path / "revision.dxf"
    draw(m, 1, 4)
    draw(r, 0.75, 8)
    d = ezdxf.readfile(r)
    e = d.modelspace().query("MTEXT").first
    e.translate(1, 0, 0)
    e.text += " elevation"
    d.saveas(r)
    ops = ops_for(m, r)
    assert len(ops) == 4
    decisions = build_initial_approvals(ops)
    for op in ops:
        (approve_op if ("annotation_width" in op.forward) == accept_width else reject_op)(
            decisions, op.op_id
        )
    d = ezdxf.readfile(m)
    assert RevisionApplier(d).apply(ops, decisions).failure_count == 0
    out = tmp_path / "issued.dxf"
    d.saveas(out)
    issued = ezdxf.readfile(out).modelspace().query("MTEXT").first
    assert issued.dxf.width == (8 if accept_width else 4)
    assert issued.text.endswith("elevation") != accept_width
    assert issued.dxf.insert.x == (4 if accept_width else 5)
    reverse = [op.model_copy(update={"forward": op.reverse, "reverse": op.forward}) for op in ops]
    assert RevisionApplier(d).apply(reverse, decisions).failure_count == 0
    d.saveas(out)
    assert not ops_for(m, out)


def column_file(path, version, width, gutter, kind="static", rotation=0, scale=1):
    d = ezdxf.new(version, units=4 if scale != 1 else 1)
    m = d.modelspace()
    m.add_line((0, 0), (18 * scale, 0))
    fields = {
        "width": width * scale,
        "gutter_width": gutter * scale,
        "dxfattribs": {"insert": (2 * scale, 4 * scale, 0), "char_height": 0.25 * scale},
    }
    if kind == "static":
        e = m.add_mtext_static_columns(["First", "Second", "Third"], height=3 * scale, **fields)
    elif kind == "auto":
        e = m.add_mtext_dynamic_auto_height_columns(
            "First second third", count=3, height=3 * scale, **fields
        )
    else:
        e = m.add_mtext_dynamic_manual_height_columns(
            "First second third", heights=[3 * scale, 4 * scale, 0], **fields
        )
    if rotation:
        e.transform(ezdxf.math.Matrix44.z_rotate(math.radians(rotation)))
    d.saveas(path)


@pytest.mark.parametrize(
    ("version", "revised"),
    [("R2013", "R2013"), ("R2018", "R2018"), ("R2013", "R2018"), ("R2018", "R2013")],
)
@pytest.mark.parametrize("kind", ["static", "auto", "manual"])
def test_column_geometry_in_master_units(tmp_path, version, revised, kind):
    m, r, packet = tmp_path / "master.dxf", tmp_path / "revision.dxf", tmp_path / "packet"
    column_file(m, version, 4, 1, kind, 35)
    column_file(r, revised, 4, 1, kind, 35, 25.4)
    assert not ops_for(m, r)
    column_file(r, revised, 7, 1.5, kind, 35, 25.4)
    (op,) = ops_for(m, r)
    assert "column width" in op.description and "gutter width" in op.description
    assert main(["bundle", str(m), str(r), "--approve-all", "--output-dir", str(packet)]) == 1
    meta = json.loads((packet / "run_metadata.json").read_text())
    out = packet / meta["output_drawing"]["filename"]
    e = ezdxf.readfile(out).modelspace().query("MTEXT").first
    assert meta["text_width_verification"]["status"] == "verified"
    assert (
        e.dxf.width,
        e.columns.width,
        e.columns.gutter_width,
        e.columns.total_width,
    ) == pytest.approx((7, 7, 1.5, 24))
    assert (
        e.all_columns_plain_text()
        == ezdxf.readfile(m).modelspace().query("MTEXT").first.all_columns_plain_text()
    )
    for i, link in enumerate(e.columns.linked_columns, 1):
        assert tuple(e.ucs().from_wcs(link.dxf.insert)) == pytest.approx((8.5 * i, 0, 0))
        assert link.dxf.width == pytest.approx(7)
    assert not ops_for(out, r)


@pytest.mark.parametrize(
    ("kind", "value"),
    [("TEXT", 0), ("TEXT", -1), ("MTEXT", -1), ("MTEXT", math.inf), ("MTEXT", math.nan)],
)
def test_invalid_native_width_rejected(tmp_path, kind, value):
    m, r = tmp_path / "m.dxf", tmp_path / "r.dxf"
    draw(m, 1, 4)
    draw(r, 0.75, 8)
    d = ezdxf.readfile(m)
    e = d.modelspace().query(kind).first
    op = next(o for o in ops_for(m, r) if o.target_handle == e.dxf.handle)
    field = "width_factor" if kind == "TEXT" else "wrap_width"
    op = op.model_copy(update={"forward": {"annotation_width": {field: value}}})
    choices = build_initial_approvals([op])
    approve_op(choices, op.op_id)
    assert RevisionApplier(d).apply([op], choices).failure_count == 1
    assert e.dxf.width == op.reverse["annotation_width"][field]


def test_width_corrupted_on_disk_withholds_delivery(tmp_path, monkeypatch, capsys):
    m, r, out, packet = (
        tmp_path / n for n in ("master.dxf", "revision.dxf", "issued.dxf", "packet")
    )
    draw(m, 1, 4)
    draw(r, 0.75, 8)
    out.write_bytes(m.read_bytes())
    save = Drawing.saveas

    def corrupt(doc, filename, *args, **kwargs):
        save(doc, filename, *args, **kwargs)
        if Path(filename).name == "drawing.dxf" or Path(filename).name.startswith(
            "master.updated."
        ):
            altered = ezdxf.readfile(filename)
            altered.modelspace().query("MTEXT").first.dxf.width = 1
            save(altered, filename)

    monkeypatch.setattr(Drawing, "saveas", corrupt)
    args = [str(m), str(r), "--approve-all"]
    assert main(["apply", *args, "--output", str(out)]) == 2
    assert "different widths" in capsys.readouterr().err
    assert out.read_bytes() == m.read_bytes()
    assert main(["bundle", *args, "--output-dir", str(packet)]) == 2
    receipt = json.loads((packet / "run_metadata.json").read_text())
    assert (
        receipt["output_drawing"] is None
        and receipt["success_count"] == 0
        and receipt["failure_count"] == 2
    )
    v = receipt["text_width_verification"]
    assert v["status"] == "failed"
    check = next(c for c in v["checks"] if c["entity_type"] == "MTEXT")
    assert (check["expected"], check["actual"]) == ({"wrap_width": 8}, {"wrap_width": 1})


def test_coincident_width_variants_match_after_reordering(tmp_path):
    paths = [tmp_path / "before.dxf", tmp_path / "after.dxf"]
    for path, widths in zip(paths, [(0.75, 1), (1, 0.75)], strict=True):
        doc = ezdxf.new()
        for width in widths:
            doc.modelspace().add_text("TAG", dxfattribs={"width": width})
            doc.modelspace().add_mtext("NOTE", dxfattribs={"width": width * 4})
        doc.saveas(path)
    assert not ops_for(*paths)


def test_linked_offsets_follow_approved_rotation_and_width(tmp_path):
    m, r = tmp_path / "master.dxf", tmp_path / "revision.dxf"
    column_file(m, "R2013", 4, 1)
    column_file(r, "R2013", 7, 1.5, rotation=32)
    packet = tmp_path / "packet"
    assert main(["bundle", str(m), str(r), "--approve-all", "--output-dir", str(packet)]) == 1
    receipt = json.loads((packet / "run_metadata.json").read_text())
    assert (
        receipt["failure_count"] == 0 and receipt["text_width_verification"]["status"] == "verified"
    )
    saved = (
        ezdxf.readfile(packet / receipt["output_drawing"]["filename"])
        .modelspace()
        .query("MTEXT")
        .first
    )
    before = ezdxf.readfile(m).modelspace().query("MTEXT").first
    after = ezdxf.readfile(r).modelspace().query("MTEXT").first
    assert saved.dxf.insert.isclose(after.dxf.insert)
    for issued, old, revised in zip(
        saved.columns.linked_columns,
        before.columns.linked_columns,
        after.columns.linked_columns,
        strict=True,
    ):
        assert issued.dxf.handle == old.dxf.handle
        assert issued.dxf.insert.isclose(revised.dxf.insert)


def test_width_rejects_changed_column_topology_without_partial_mutation(tmp_path):
    m, r = tmp_path / "master.dxf", tmp_path / "revision.dxf"
    column_file(m, "R2018", 4, 1, "static")
    column_file(r, "R2018", 7, 2, "auto")
    op = next(op for op in ops_for(m, r) if "annotation_width" in op.forward)
    d = ezdxf.readfile(m)
    note = d.modelspace().query("MTEXT").first
    choices = build_initial_approvals([op])
    approve_op(choices, op.op_id)
    result = RevisionApplier(d).apply([op], choices)
    assert result.failure_count == 1 and "incompatible column layouts" in result.applied[0].error
    assert (note.dxf.width, note.columns.width, note.columns.gutter_width) == (4, 4, 1)
