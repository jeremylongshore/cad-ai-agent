"""Reopen the issued DXF and its tables after approving native graphic overrides."""

import hashlib
import json

import ezdxf
import pytest

from cad_dxf_agent.cli.main import main
from cad_dxf_agent.core.comparison.applier import RevisionApplier
from cad_dxf_agent.core.comparison.approval import approve_op, build_initial_approvals, reject_op
from cad_dxf_agent.core.comparison.engine import ComparisonEngine
from cad_dxf_agent.core.comparison.revision_ops import comparison_result_to_ops

FIELDS = ("color", "true_color", "linetype", "lineweight", "ltscale", "transparency", "invisible")


def sketch():
    doc = ezdxf.new(units=1)
    doc.modelspace().add_line((0, 0), (20, 0))
    return doc


def add_tables(doc, pattern=(1.0, 0.6, -0.4), color=3):
    doc.linetypes.new("FIELD_DASH", dxfattribs={"pattern": pattern})
    layer = doc.layers.new(
        "SURVEY", dxfattribs={"color": color, "linetype": "FIELD_DASH", "lineweight": 35}
    )
    layer.rgb = (20, 30, 40)
    layer.transparency = 0.25


def fields(entity):
    return {k: getattr(entity.dxf, k) for k in FIELDS}


def pattern(doc):
    return [
        value
        for code, value in doc.linetypes.get("FIELD_DASH").pattern_tags.tags
        if code in (40, 49)
    ]


@pytest.mark.parametrize("inherit", ["BYLAYER", "BYBLOCK", "FIELD_DASH"])
def test_added_entity_and_resources_in_native_delivery(tmp_path, inherit):
    master, revision = tmp_path / "master.dxf", tmp_path / "revision.dxf"
    doc = sketch()
    doc.saveas(master)
    add_tables(doc)
    props = {
        "layer": "SURVEY",
        "linetype": inherit,
        "color": 0 if inherit == "BYBLOCK" else 256,
        "lineweight": -2 if inherit == "BYBLOCK" else -1,
        "ltscale": 2.5,
    }
    if inherit == "FIELD_DASH":
        props.update(color=1, true_color=0xAA2244, lineweight=50, transparency=0x020000BB)
    doc.modelspace().add_line((3, 2), (8, 5), dxfattribs=props)
    doc.saveas(revision)
    original = [p.read_bytes() for p in (master, revision)]
    out, packet = tmp_path / "issued.dxf", tmp_path / "bundle"
    args = [str(master), str(revision), "--approve-all"]
    assert main(["apply", *args, "--output", str(out)]) == 1
    assert main(["bundle", *args, "--output-dir", str(packet)]) == 1
    receipt = json.loads((packet / "run_metadata.json").read_text())
    bundled = packet / receipt["output_drawing"]["filename"]
    assert receipt["failure_count"] == 0
    assert hashlib.sha256(bundled.read_bytes()).hexdigest() == receipt["output_drawing"]["sha256"]
    assert [receipt["master_hash"], receipt["revision_hash"]] == [
        hashlib.sha256(b).hexdigest() for b in original
    ]
    expected = ezdxf.readfile(revision)
    for path in (out, bundled):
        drawing = ezdxf.readfile(path)
        first, added = drawing.modelspace().query("LINE")
        assert first.dxf.start == (0, 0, 0) and first.dxf.end == (20, 0, 0)
        assert added.dxf.start == (3, 2, 0) and added.dxf.end == (8, 5, 0)
        assert fields(added) == fields(expected.modelspace().query("LINE")[-1])
        layer = drawing.layers.get(added.dxf.layer)
        assert (
            layer.dxf.linetype == "FIELD_DASH" and layer.color == 3 and layer.dxf.lineweight == 35
        )
        assert (
            layer.rgb == (20, 30, 40)
            and layer.transparency == expected.layers.get("SURVEY").transparency
        )
        assert pattern(drawing) == pattern(expected)
    assert original == [p.read_bytes() for p in (master, revision)]


@pytest.mark.parametrize("accept_style", [True, False])
def test_remove_true_color_independently_of_move(tmp_path, accept_style):
    master, revision = tmp_path / "master.dxf", tmp_path / "revision.dxf"
    doc = sketch()
    entity = doc.modelspace().query("LINE").first
    entity.dxf.true_color = 0xFF1234
    entity.dxf.color = 1
    doc.saveas(master)
    entity.dxf.discard("true_color")
    entity.dxf.color = 0
    entity.translate(0, 0.5, 0)
    doc.saveas(revision)
    ops = comparison_result_to_ops(ComparisonEngine().compare(master, revision))
    assert {op.op_type.value for op in ops} == {"move", "modify_attributes"}
    style = next(op for op in ops if "appearance" in op.forward)
    assert "true color #FF1234 → unset" in style.description and "color" in style.description
    decisions = build_initial_approvals(ops)
    for op in ops:
        (approve_op if (op == style) == accept_style else reject_op)(decisions, op.op_id)
    doc = ezdxf.readfile(master)
    result = RevisionApplier(doc).apply(ops, decisions)
    assert result.success_count == result.rejected_count == 1
    out = tmp_path / "issued.dxf"
    doc.saveas(out)
    e = ezdxf.readfile(out).modelspace().query("LINE").first
    assert e.dxf.start.y == (0 if accept_style else 0.5)
    assert e.dxf.color == (0 if accept_style else 1)
    assert e.dxf.get("true_color") == (None if accept_style else 0xFF1234)
    if accept_style:
        reverse = style.model_copy(update={"forward": style.reverse})
        assert RevisionApplier(doc).apply([reverse], decisions).success_count == 1
        assert doc.modelspace().query("LINE").first.dxf.true_color == 0xFF1234


@pytest.mark.parametrize("conflict", ["layer", "pattern", "missing", "version"])
def test_failed_resource_keeps_previously_issued_drawing(tmp_path, capsys, conflict):
    master, revision, out = (tmp_path / f"{name}.dxf" for name in ("master", "revision", "issued"))
    doc = ezdxf.new("R2000" if conflict == "version" else "R2010", units=1)
    doc.modelspace().add_line((0, 0), (10, 0))
    if conflict == "layer":
        add_tables(doc, color=4)
    elif conflict == "pattern":
        doc.linetypes.new("FIELD_DASH", dxfattribs={"pattern": [2, 1, -1]})
    doc.saveas(master)
    doc = ezdxf.new(units=1)
    doc.modelspace().add_line((0, 0), (10, 0))
    add_tables(doc)
    doc.modelspace().add_circle(
        (5, 5),
        1,
        dxfattribs={
            "layer": "SURVEY",
            "true_color": 0xFF0000,
            "linetype": "UNDECLARED" if conflict == "missing" else "FIELD_DASH",
        },
    )
    doc.saveas(revision)
    out.write_bytes(master.read_bytes())
    assert main(["apply", str(master), str(revision), "--approve-all", "--output", str(out)]) == 2
    error = {
        "layer": "different properties",
        "pattern": "different pattern",
        "missing": "Undefined linetype",
        "version": "newer master",
    }[conflict]
    assert error in capsys.readouterr().err
    assert out.read_bytes() == master.read_bytes()
    doc = ezdxf.readfile(master)
    ops = comparison_result_to_ops(ComparisonEngine().compare(master, revision))
    assert RevisionApplier(doc).apply(ops, build_initial_approvals(ops)).failure_count == 1
    assert len(doc.modelspace()) == 1
    assert ("SURVEY" in doc.layers) == (conflict == "layer")
    assert ("FIELD_DASH" in doc.linetypes) == (conflict in {"layer", "pattern"})


def test_dashes_respect_drawing_units_and_global_scale(tmp_path):
    master, revision, out = (tmp_path / f"{name}.dxf" for name in ("master", "revision", "issued"))
    doc = sketch()
    doc.header["$LTSCALE"] = 2
    doc.saveas(master)
    src = ezdxf.new(units=4)
    src.header["$LTSCALE"] = 4
    src.modelspace().add_line((0, 0), (508, 0))
    add_tables(src, pattern=[25.4, 15.24, -10.16])
    src.modelspace().add_line(
        (76.2, 50.8), (203.2, 127), dxfattribs={"layer": "SURVEY", "ltscale": 3}
    )
    src.saveas(revision)
    assert main(["apply", str(master), str(revision), "--approve-all", "--output", str(out)]) == 1
    result = ezdxf.readfile(out)
    added = result.modelspace().query("LINE")[-1]
    assert pattern(result) == pytest.approx([1, 0.6, -0.4])
    assert result.header["$LTSCALE"] * added.dxf.ltscale == 12
    assert added.dxf.start.isclose((3, 2, 0))
    assert ComparisonEngine().compare(out, revision).total_changes == 0


@pytest.mark.parametrize("installed", [True, False])
def test_complex_linetype_requires_matching_font_dependency(tmp_path, installed, capsys):
    master, revision, out = (tmp_path / f"{name}.dxf" for name in ("master", "revision", "issued"))
    for path, new in [(master, False), (revision, True)]:
        doc = sketch()
        if installed or new:
            if new:
                doc.styles.new("EXTRA")  # Source and master font handles can differ.
            doc.styles.new("FIELD_FONT", dxfattribs={"font": "survey.shx"})
            doc.linetypes.new(
                "SURVEY_TEXT",
                dxfattribs={"pattern": 'A,.5,-.2,["GAS",FIELD_FONT,S=.1],-.3', "length": 1.0},
            )
        if new:
            doc.modelspace().add_line((1, 2), (2, 3), dxfattribs={"linetype": "SURVEY_TEXT"})
        doc.saveas(path)
    rc = main(["apply", str(master), str(revision), "--approve-all", "--output", str(out)])
    if installed:
        assert rc == 1
        doc = ezdxf.readfile(out)
        line = doc.modelspace().query("LINE")[-1]
        pattern = doc.linetypes.get(line.dxf.linetype).pattern_tags
        assert doc.entitydb[pattern.get_style_handle()].dxf.font == "survey.shx"
    else:
        assert rc == 2 and not out.exists()
        assert "unsupported linetype definition for SURVEY_TEXT" in capsys.readouterr().err


def test_polyline_appearance_preserves_independent_vertex_linetype(tmp_path):
    master, revision, out = (tmp_path / f"{name}.dxf" for name in ("master", "revision", "issued"))
    for path, new in [(master, False), (revision, True)]:
        doc = sketch()
        add_tables(doc)
        poly = doc.modelspace().add_polyline2d([(1, 2), (3, 4)])
        if new:
            poly.dxf.linetype = "FIELD_DASH"
        poly.vertices[1].dxf.linetype = "CONTINUOUS"
        doc.saveas(path)
    assert main(["apply", str(master), str(revision), "--approve-all", "--output", str(out)]) == 1
    for path in [out, revision]:
        poly = ezdxf.readfile(path).modelspace().query("POLYLINE").first
        assert poly.dxf.linetype == "FIELD_DASH"
        assert [v.dxf.linetype for v in poly.vertices] == ["FIELD_DASH", "CONTINUOUS"]
