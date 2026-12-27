"""Issue only the four approved values in an existing paper-space text grid."""

import hashlib

import ezdxf
import pytest

from cad_dxf_agent.core import issue_revision as writer
from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.models.config_schema import RuleConfig
from tests.fixtures.revision.dimensions.build_sheet import associate
from tests.unit.test_issue_revision import ENTRY, SHEET, approved, signatures

ROWS = [("7C", "7D", "7E", "7F"), ("80", "81", "82", "83")]


def approve(source, *, rows=ROWS, **kwargs):
    return approved(source, layout="Grid", target="text", rows=rows, **kwargs)


def values(doc, handles):
    rev, date, description, initials = [doc.entitydb[h] for h in handles]
    return [rev.dxf.text, date.dxf.text, description.text, initials.dxf.text]


def test_issue_existing_grid_only_and_replay(tmp_path):
    source = tmp_path / "original.dxf"
    doc = ezdxf.readfile(SHEET)
    dim = doc.modelspace().add_linear_dim(base=(0, 8), p1=(0, 0), p2=(75, 0))
    dim.render()
    associate(doc, dim.dimension, doc.entitydb["84"])
    note = doc.modelspace().add_text("Earlier AI note", dxfattribs={"layer": "AI_REV_NOTES"})
    doc.saveas(source)
    source.write_bytes(source.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    original = source.read_bytes()
    out = tmp_path / "delivery"
    args = approve(source)
    receipt = writer.issue_revision(source, *args, out)
    assert receipt.row == 2 and receipt.block is None and receipt.target == "text"
    assert receipt.dimensions_checked == 1
    assert [change.tag for change in receipt.changes] == ["REV", "DATE", "DESC", "BY"]
    assert [change.handle for change in receipt.changes] == list(ROWS[1])
    issued = out / "issued.dxf"
    delivered = issued.read_bytes()
    assert hashlib.sha256(delivered).hexdigest() == receipt.output_sha256
    pairs = zip(original.splitlines(True), delivered.splitlines(True), strict=True)
    assert [(a, b) for a, b in pairs if a != b] == [
        (b"\r\n", value.encode() + b"\r\n") for value in ENTRY.values()
    ]
    after = ezdxf.readfile(issued)
    assert values(after, ROWS[0]) == ["A", "2026-10-12", "Issued for review", "JD"]
    assert values(after, ROWS[1]) == list(ENTRY.values())
    assert after.entitydb["82"].dxftype() == "MTEXT"
    assert after.entitydb[note.dxf.handle].dxf.text == "Earlier AI note"
    assert after.entitydb[dim.dimension.dxf.handle].get_measurement() == 75
    for block in ("4D", "5C"):
        assert [a.dxfattribs() for a in after.entitydb[block].attribs] == [
            a.dxfattribs() for a in ezdxf.readfile(source).entitydb[block].attribs
        ]
    assert after.layers.get("Seal").is_locked()
    assert not after.audit().errors
    before = signatures(out)
    assert writer.issue_revision(source, *args, out) == writer.verify_issue(source, out) == receipt
    assert signatures(out) == before and source.read_bytes() == original
    with pytest.raises(ReviewError, match="table is full"):
        writer.issue_revision(issued, *approve(issued, revision="D"), tmp_path / "full")
    assert not (tmp_path / "full").exists()


def test_translated_grid_with_new_handles_outside_label_and_reversed_lines(tmp_path):
    doc = ezdxf.readfile(SHEET)
    grid = doc.layout("Grid")
    for entity in grid:
        if entity.dxftype() == "LINE":
            entity.dxf.start, entity.dxf.end = entity.dxf.end, entity.dxf.start
        entity.translate(-20.5, 104, 0)
    grid.add_text("Unrelated", dxfattribs={"insert": (300, 300)})
    handles = []
    for handle in ROWS[0]:
        old = doc.entitydb[handle]
        new = old.copy()
        grid.delete_entity(old)
        grid.add_entity(new)
        if new.dxftype() == "MTEXT":
            new.text = ""
        else:
            new.dxf.text = ""
        handles.append(new.dxf.handle)
    source = tmp_path / "shifted.dxf"
    doc.saveas(source)
    out = tmp_path / "issued"
    approval = approve(source, rows=[handles, ROWS[1]])
    assert writer.issue_revision(source, *approval, out).row == 1
    after = ezdxf.readfile(out / "issued.dxf")
    assert values(after, handles) == list(ENTRY.values())
    assert values(after, ROWS[1]) == [""] * 4


@pytest.mark.parametrize(
    "case",
    [
        "missing",
        "duplicate",
        "overlay",
        "crossing",
        "misplaced",
        "rotated",
        "header",
        "formatted",
        "width",
        "height",
        "partial",
        "off",
        "locked",
        "nonplot",
        "defpoints",
        "protected",
        "xref",
        "style",
        "rule-lock",
        "header-lock",
        "direction",
        "invisible",
        "extended",
        "hidden",
        "wrong-map",
        "overflow",
        "history-overflow",
        "wrong-units",
        "duplicate-revision",
    ],
)
def test_unqualified_grid_leaves_only_original(tmp_path, case):
    source = tmp_path / "source.dxf"
    doc = ezdxf.readfile(SHEET)
    grid = doc.layout("Grid")
    db = doc.entitydb
    rules = RuleConfig()
    options = {}
    if case == "missing":
        grid.delete_entity(db["70"])
    elif case == "duplicate":
        grid.add_entity(db["82"].copy())
    elif case == "overlay":
        grid.add_text("Occupied", dxfattribs={"insert": (60, 9)})
    elif case == "crossing":
        grid.add_line((-5, 6), (200, 6))
    elif case == "misplaced":
        db["82"].dxf.insert = (58, 10)
    elif case == "rotated":
        db["81"].dxf.rotation = 90
    elif case == "header":
        db["78"].dxf.text = "BY"
    elif case == "formatted":
        db["7E"].text = r"{\C1;Issued}"
    elif case == "width":
        db["82"].dxf.width = 8
    elif case == "height":
        db["81"].dxf.height = 10
    elif case == "partial":
        db["83"].dxf.text = "XX"
    elif case == "off":
        doc.layers.get("Sheet").off()
    elif case == "locked":
        doc.layers.get("Sheet").lock()
    elif case == "defpoints":
        doc.layers.get("Defpoints").dxf.plot = 1
        db["78"].dxf.layer = "Defpoints"
    elif case == "nonplot":
        doc.layers.get("Sheet").dxf.plot = 0
    elif case == "protected":
        rules = RuleConfig(protected_layers=["Sheet"])
    elif case == "xref":
        doc.add_xref_def("external.dxf", "X")
        grid.add_blockref("X", (2, 10))
    elif case == "style":
        doc.styles.get("Standard").dxf.width = 2
    elif case in ("rule-lock", "header-lock"):
        db["70" if case == "rule-lock" else "79"].dxf.layer = "Seal"
    elif case == "direction":
        db["82"].dxf.text_direction = (0, -1, 0)
    elif case == "invisible":
        db["83"].dxf.invisible = 1
    elif case == "extended":
        db["7A"].new_extension_dict()
    elif case == "hidden":
        doc.layers.get("Sheet").freeze()
    elif case == "wrong-map":
        options["rows"] = [ROWS[0], ("81", "80", "82", "83")]
    elif case == "history-overflow":
        db["7E"].text = "X" * 100
    elif case == "overflow":
        options["description"] = "X" * 29
    elif case == "wrong-units":
        doc.units = 1
    elif case == "duplicate-revision":
        options["revision"] = "a"
    doc.saveas(source)
    original = source.read_bytes()
    args = approve(source, **options)
    with pytest.raises(ReviewError):
        writer.issue_revision(source, *args, tmp_path / "rejected", rules=rules)
    assert source.read_bytes() == original
    assert list(tmp_path.iterdir()) == [source]


@pytest.mark.parametrize("extra", [b"  3\n\n", b"  1\n\n", b"330\n6B\n", b"100\nAcDbMText\n"])
def test_raw_mtext_ambiguity_rejected_before_patch(tmp_path, extra, monkeypatch):
    source = tmp_path / "source.dxf"
    data = SHEET.read_bytes().replace(b"\r\n", b"\n")
    marker = b" 71\n1\n  1\n\n  0\nTEXT\n  5\n83\n"
    assert data.count(marker) == 1
    source.write_bytes(data.replace(marker, extra + marker))
    args = approve(source)
    monkeypatch.setattr(writer, "_patch", lambda *_: pytest.fail("patch called"))
    with pytest.raises(ReviewError, match="native grid record"):
        writer.issue_revision(source, *args, tmp_path / "blocked")
    assert list(tmp_path.iterdir()) == [source]


def test_duplicate_raw_handle_past_reader_eof(tmp_path):
    source = tmp_path / "source.dxf"
    source.write_bytes(SHEET.read_bytes() + b"  0\nMTEXT\n  5\n82\n")
    args = approve(source)
    with pytest.raises(ReviewError, match="Ambiguous"):
        writer.issue_revision(source, *args, tmp_path / "delivery")
    assert list(tmp_path.iterdir()) == [source]


def test_grid_stale_approval_and_interrupted_write(tmp_path, monkeypatch):
    source = tmp_path / "source.dxf"
    original = SHEET.read_bytes()
    source.write_bytes(original)
    preview, approval = approve(source)
    out = tmp_path / "delivery"
    with pytest.raises(ReviewError, match="Approval does not match"):
        writer.issue_revision(source, preview + b" ", approval, out)
    source.write_bytes(original.replace(b"Issued for review", b"Newer issue"))
    with pytest.raises(ReviewError, match="drawing changed"):
        writer.issue_revision(source, preview, approval, out)
    source.write_bytes(original)

    def interrupt(_, stream, *args):
        stream.write(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(writer, "_patch", interrupt)
    with pytest.raises(ReviewError, match="disk full"):
        writer.issue_revision(source, preview, approval, out)
    assert list(tmp_path.iterdir()) == [source]
    assert source.read_bytes() == original
