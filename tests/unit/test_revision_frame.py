"""A genuinely empty revision cell has a position but no DXF handle."""

import hashlib
import json
import re
from zipfile import ZipFile

import ezdxf
import pytest
from ezdxf import xref

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core import issue_revision as writer
from cad_dxf_agent.core.issue_revision import issue_revision, verify_issue
from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.core.revision_table import review_table
from cad_dxf_agent.core.xref_graph import XrefRequest, package_xrefs, resolve_xrefs
from cad_dxf_agent.models.config_schema import RuleConfig
from cad_dxf_agent.models.revision_table import RevisionEntry, RowApproval, Selection
from tests.unit.test_issue_revision import ENTRY, SHEET

FRAME = SHEET.with_name("frame.dxf")


def frames(path):
    return {t.layout: t for t in review_table(path).tables if t.kind == "framed"}


def proposal(path=FRAME, layout="Model", archive=None, **fields):
    t = frames(path)[layout]
    selection = Selection(
        layout=t.layout,
        target=t.target,
        rows=t.suggested_rows,
        entry=RevisionEntry(**{**ENTRY, **fields}),
    )
    return review_table(path, selection, drawing_set=archive)


def sign(preview):
    saved = preview.model_dump_json(indent=2).encode()
    return saved, RowApproval(preview_sha256=hashlib.sha256(saved).hexdigest(), reviewer="Reviewer")


@pytest.mark.parametrize("layout,target,count", [("Model", "34", 3), ("Issue sheet", "43", 2)])
@pytest.mark.parametrize("crlf", [False, True])
def test_insert_exactly_four_labels_retry_and_fill_every_row(tmp_path, layout, target, count, crlf):
    path = tmp_path / "original.dxf"
    source = FRAME.read_bytes().replace(b"\r\n", b"\n")
    if crlf:
        source = source.replace(b"\n", b"\r\n")
    path.write_bytes(source)
    for i in range(count):
        preview = proposal(path, layout, revision=str(i))
        assert preview.destination == i + 1 and preview.selection.target == target
        assert all(c.handle == "" for c in preview.current[i])
        before = path.read_bytes()
        out = tmp_path / str(i)
        pair = sign(preview)
        result = issue_revision(path, *pair, out)
        assert issue_revision(path, *pair, out) == result == verify_issue(path, out)
        assert before == path.read_bytes()
        original = ezdxf.readfile(path)
        path = out / "issued.dxf"
        updated = ezdxf.readfile(path)
        new = path.read_bytes()
        cells = frames(path)[layout].cells
        assert len(result.changes) == 4
        for j, change in enumerate(result.changes):
            e = updated.entitydb[change.handle]
            assert change.handle not in original.entitydb
            assert (
                e.dxftype() == "TEXT" and e.dxf.owner == updated.layout(layout).block_record_handle
            )
            assert e.dxf.align_point == preview.current[i][j].position
            assert e.dxf.text == change.after == cells[i * 4 + j].text
            assert e.dxf.layer == "Revisions" and e.dxf.style == "Standard"
            pattern = (
                rb"(?m)^  0\r?\nTEXT\r?\n  5\r?\n"
                + change.handle.encode()
                + rb"\r?\n.*?(?=^  0\r?\n)"
            )
            new, n = re.subn(pattern, b"", new, flags=re.DOTALL)
            assert n == 1

        def normalize(data):
            return re.sub(rb"(\$HANDSEED\r?\n  5\r?\n)[0-9A-F]+", rb"\1", data, count=1)

        assert normalize(new) == normalize(before)
        assert int(updated.header["$HANDSEED"], 16) > int(result.changes[-1].handle, 16)
        assert updated.layers.get("Control").is_locked()
        assert "Duplicate revision" in str(proposal(path, layout, revision=str(i)).problems)
    assert "full" in str(proposal(path, layout).problems)


@pytest.mark.parametrize(
    "problem",
    ["partial", "gap", "duplicate", "reordered", "omitted", "too long", "protected", "locked"],
)
def test_refuse_unreviewable_rows(tmp_path, problem):
    doc = ezdxf.readfile(FRAME)
    p = tmp_path / "modified.dxf"
    if problem == "locked":
        doc.layers.get("Rules").lock()
    if problem in ("partial", "gap", "duplicate"):
        for i, value in enumerate(ENTRY.values()):
            if problem == "partial" and i:
                break
            x = (13.5, 39.5, 76.5, 176.5)[i]
            y = 63 if problem == "gap" else 73
            doc.modelspace().add_text(
                value,
                dxfattribs={
                    "height": 2,
                    "insert": (x, y - 1),
                    "valign": 2,
                    "align_point": (x, y),
                    "layer": "Revisions",
                },
            )
    doc.saveas(p)
    preview = proposal(
        p,
        revision="c" if problem == "duplicate" else "A",
        description="X" * 25 if problem == "too long" else "Approved",
    )
    if problem in ("reordered", "omitted"):
        rows = preview.selection.rows
        modified = rows[::-1] if problem == "reordered" else rows[1:]
        preview = review_table(p, preview.selection.model_copy(update={"rows": modified}))
    rules = RuleConfig(protected_layers=["Rules"]) if problem == "protected" else None
    if not rules:
        assert not preview.destination and preview.problems
    with pytest.raises(ReviewError):
        issue_revision(p, *sign(preview), tmp_path / "result", rules=rules)
    assert not (tmp_path / "result").exists()


@pytest.mark.parametrize(
    "problem",
    [
        "crossing",
        "inset",
        "missing",
        "extra",
        "bulge",
        "hidden",
        "defpoints",
        "thickness",
        "style",
        "tilt",
        "wrong units",
        "misaligned",
        "field",
    ],
)
def test_ambiguous_frame_never_gets_an_issue_target(tmp_path, problem):
    doc = ezdxf.readfile(FRAME)
    model = doc.modelspace()
    line = next(e for e in model.query("LINE") if e.dxf.layer == "Rules")
    title = next(e for e in model.query("TEXT") if e.dxf.text == "REV")
    if problem == "crossing":
        model.add_line((0, 60), (250, 60))
    elif problem == "inset":
        model.add_lwpolyline([(10, 20), (14, 55), (245, 30)])
    elif problem == "missing":
        model.delete_entity(line)
    elif problem == "extra":
        model.add_line(line.dxf.start, line.dxf.end)
    elif problem == "bulge":
        doc.entitydb["34"][1] = (12, 48, 0, 0, 1)
    elif problem == "hidden":
        title.dxf.invisible = 1
    elif problem == "defpoints":
        title.dxf.layer = "Defpoints"
    elif problem == "thickness":
        doc.entitydb["34"].dxf.thickness = 1
    elif problem == "style":
        doc.styles.get("Standard").dxf.width = 1.2
    elif problem == "tilt":
        title.dxf.rotation = 5
    elif problem == "wrong units":
        doc.units = 6
    elif problem == "misaligned":
        title.dxf.align_point = (12, 80)
    else:
        model.add_text("%<field>%", dxfattribs={"insert": (45, 72), "height": 2})
    path = tmp_path / "control.dxf"
    doc.saveas(path)
    assert "Model" not in frames(path)


def test_approval_change_interruption_and_raw_ambiguity(tmp_path, monkeypatch):
    saved, approval = sign(proposal())
    out = tmp_path / "delivery"
    with pytest.raises(ReviewError):
        issue_revision(FRAME, saved + b" ", approval, out)
    original = FRAME.read_bytes()
    altered = tmp_path / "altered.dxf"
    altered.write_bytes(original.replace(b"\n34\n330", b"\n34\n  5\n34\n330", 1))
    assert altered.read_bytes() != original
    with pytest.raises(ReviewError):
        issue_revision(altered, saved, approval, out)
    with pytest.raises(ReviewError):
        issue_revision(altered, *sign(proposal(altered)), out)

    def fail(*args):
        raise OSError("Interrupted readback")

    monkeypatch.setattr(writer, "_readback", fail)
    with pytest.raises(ReviewError, match="Interrupted readback"):
        issue_revision(FRAME, saved, approval, out)
    assert not out.exists() and FRAME.read_bytes() == original


def test_cli_explicit_frame_and_archived_template(tmp_path):
    preview = tmp_path / "preview.json"
    template = tmp_path / "mapping.json"
    cmd = [
        "revision-table",
        str(FRAME),
        "--layout",
        "Model",
        "--target",
        "34",
        "--entry",
        *ENTRY.values(),
    ]
    assert (
        main([*cmd, "--detect-grid", "--output", str(preview), "--save-template", str(template)])
        == 0
    )
    assert main(["revision-table", str(FRAME), "--verify", str(preview)]) == 0
    out = tmp_path / "again.json"
    assert main([*cmd, "--template", str(template), "--output", str(out)]) == 0
    first = json.loads(preview.read_bytes())
    assert first["selection"]["template_identity"] is None
    first["selection"]["template_identity"] = json.loads(template.read_bytes())["identity"]
    assert json.loads(out.read_bytes()) == first
    assert main(["revision-table", str(FRAME), "--verify", str(out)]) == 0


def test_set_issue_preserves_the_referenced_drawing(tmp_path):
    doc = ezdxf.readfile(FRAME)
    xref.attach(doc, block_name="ControlRef", filename="survey.dxf")
    source = tmp_path / "host.dxf"
    doc.saveas(source)
    original = tmp_path / "original.zip"
    with ZipFile(original, "x") as z:
        z.write(source, source.name)
        z.writestr("survey.dxf", FRAME.read_bytes())
    request = XrefRequest(archive=original, host=source.name)
    archive = tmp_path / "set.zip"
    package_xrefs(request, resolve_xrefs(request), archive)
    assert not proposal(source, "Issue sheet").destination
    saved, approval = sign(proposal(source, "Issue sheet", archive))
    out = tmp_path / "delivery"
    result = issue_revision(source, saved, approval, out, drawing_set=archive)
    assert verify_issue(source, out, drawing_set=archive) == result
    with ZipFile(out / "issued-set.zip") as z:
        assert z.read("survey.dxf") == FRAME.read_bytes()
        assert z.read("host.dxf") == (out / "issued.dxf").read_bytes()
