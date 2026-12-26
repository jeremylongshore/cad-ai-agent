"""End-to-end controls for a complete native schedule in reverse entity order."""

import json

import ezdxf
import pytest

from cad_dxf_agent.cli import revision_table as cli
from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.issue_revision import issue_revision, verify_issue
from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.core.revision_table import review_table
from tests.fixtures.revision.title_blocks.build_register import HISTORY, add_register
from tests.unit.test_issue_revision import ENTRY, SHEET, approved
from tests.unit.test_revision_grid import values

REGISTER = SHEET.with_name("register.dxf")
ROWS = [
    ("AD", "AC", "AB", "AA"),
    ("A9", "A8", "A7", "A6"),
    ("A5", "A4", "A3", "A2"),
    ("A1", "A0", "9F", "9E"),
    ("9D", "9C", "9B", "9A"),
]


def suggested(source):
    return next(t.suggested_rows for t in review_table(source).tables if t.layout == "Register")


def approve(source, rows, code="D"):
    return approved(source, layout="Register", target="text", rows=rows, revision=code)


def test_issue_next_two_rows_preserves_every_other_byte(tmp_path):
    source = REGISTER
    for index, code in [(3, "D"), (4, "E")]:
        before = source.read_bytes()
        assert suggested(source) == ROWS
        preview, approval = approve(source, ROWS, code)
        out = tmp_path / code
        receipt = issue_revision(source, preview, approval, out)
        assert receipt.row == index + 1
        assert [c.handle for c in receipt.changes] == list(ROWS[index])
        assert (
            issue_revision(source, preview, approval, out) == verify_issue(source, out) == receipt
        )
        assert source.read_bytes() == before
        source = out / "issued.dxf"
        lines = zip(before.splitlines(), source.read_bytes().splitlines(), strict=True)
        assert [(old, new) for old, new in lines if old != new] == [
            (b"", v.encode()) for v in reversed([code, *list(ENTRY.values())[1:]])
        ]
        doc = ezdxf.readfile(source)
        assert [tuple(values(doc, r)) for r in ROWS[:3]] == list(HISTORY)
        assert [values(doc, r)[0] for r in ROWS[3:]] == ["D", "" if index == 3 else "E"]
        assert doc.layers.get("Seal").is_locked() and not doc.audit().errors
    with pytest.raises(ReviewError, match="table is full"):
        issue_revision(source, *approve(source, ROWS, "F"), tmp_path / "full")
    assert not (tmp_path / "full").exists()


@pytest.mark.parametrize("count", [1, 2, 12, 100])
def test_issue_final_grid_slot(tmp_path, count):
    doc = ezdxf.new("R2013", units=4)
    doc.layers.new("Sheet")
    doc.layouts.rename("Layout1", "Register")
    history = [(str(i), "2026-12-01", "For review", "MC") for i in range(1, count)]
    rows = add_register(doc.layout(), count, history=history)
    source = tmp_path / "input.dxf"
    doc.saveas(source)
    assert suggested(source) == rows
    result = issue_revision(source, *approve(source, rows), tmp_path / "issue")
    assert result.row == count and [c.handle for c in result.changes] == list(rows[-1])


@pytest.mark.parametrize(
    "damage",
    [
        "short",
        "duplicate",
        "crowded",
        "overlap",
        "missing",
        "locked",
        "oversize",
        "elevation",
        "hidden",
    ],
)
def test_no_suggestion_or_issue_for_invalid_grid(tmp_path, damage):
    doc = ezdxf.new("R2013", units=4)
    doc.layers.new("Sheet")
    doc.layouts.rename("Layout1", "Register")
    sheet = doc.layout()
    count = 101 if damage == "oversize" else 5
    rows = add_register(sheet, count, widths=(25, 37, 94 if damage == "crowded" else 108, 20))
    if damage == "short":
        sheet.query("LINE").first.dxf.end = (20, 12)
    if damage == "duplicate":
        sheet.add_entity(sheet.query("LINE").first.copy())
    if damage == "overlap":
        sheet.add_text("Occupied", dxfattribs={"insert": (25, 27)})
    if damage == "missing":
        sheet.delete_entity(doc.entitydb[rows[-1][-1]])
    if damage == "locked":
        doc.layers.new("Old").lock()
        doc.entitydb[rows[0][0]].dxf.layer = "Old"
    if damage == "elevation":
        doc.entitydb[rows[-1][1]].dxf.insert = (45.5, 17, 2)
    if damage == "hidden":
        doc.entitydb[rows[0][0]].dxf.invisible = 1
    source = tmp_path / "input.dxf"
    doc.saveas(source)
    assert not suggested(source)
    before = source.read_bytes()
    with pytest.raises(ReviewError):
        issue_revision(source, *approve(source, rows[:100]), tmp_path / "out")
    assert source.read_bytes() == before and not (tmp_path / "out").exists()


def test_disjoint_grids_require_explicit_selection_and_all_rows(tmp_path):
    doc = ezdxf.readfile(REGISTER)
    second = add_register(doc.layout("Register"), left=320)
    source = tmp_path / "two.dxf"
    doc.saveas(source)
    assert not suggested(source)
    with pytest.raises(ReviewError, match="complete mapped row order"):
        issue_revision(source, *approve(source, second[:-1]), tmp_path / "omitted")
    assert not (tmp_path / "omitted").exists()
    out = tmp_path / "issue"
    issue_revision(source, *approve(source, second), out)
    result = ezdxf.readfile(out / "issued.dxf")
    assert values(result, ROWS[3]) == [""] * 4
    assert values(result, second[3])[0] == "D"


@pytest.mark.parametrize("rows", [ROWS[1:], ROWS[:-1], ROWS[::-1], [*ROWS[:3], ROWS[4], ROWS[3]]])
def test_reject_incomplete_or_reordered_mapping_before_approval(rows):
    preview, _ = approve(REGISTER, rows)
    saved = json.loads(preview)
    assert saved["destination"] is None and "Map every grid row" in saved["problems"][0]


def test_detect_grid_binds_selected_sheet_and_exact_source(tmp_path, monkeypatch):
    source = tmp_path / "drawing.dxf"
    source.write_bytes(REGISTER.read_bytes())
    preview = tmp_path / "preview.json"
    args = [
        "revision-table",
        str(source),
        "--detect-grid",
        "--entry",
        "D",
        "2026-12-25",
        "Review",
        "JD",
        "--output",
        str(preview),
    ]
    assert main([*args, "--layout", "A-102", "--target", "5C"]) == 2
    assert main([*args, "--layout", "A-102", "--target", "text"]) == 2
    assert not preview.exists()
    cmd = [*args, "--layout", "Register", "--target", "text"]
    assert main(cmd) == 0
    assert json.loads(preview.read_bytes())["destination"] == 4
    preview.unlink()

    def changed(path, *args, **kwargs):
        report = review_table(path, *args, **kwargs)
        source.write_bytes(source.read_bytes().replace(b"Field check", b"Field audit"))
        return report

    monkeypatch.setattr(cli, "review_table", changed)
    assert main(cmd) == 2 and not preview.exists()


@pytest.mark.parametrize("damage", ["inside", "border", "unknown", "linked"])
def test_empty_text_can_only_be_excluded_if_plain_and_outside(tmp_path, damage):
    doc = ezdxf.readfile(REGISTER)
    sheet = doc.layout("Register")
    cell = doc.entitydb["9A"].copy()
    sheet.add_entity(cell)
    cell.dxf.insert = {"inside": (20, 26), "border": (18.5, 12)}.get(damage, (400, 100))
    if damage == "unknown":
        cell.dxf.rotation = 90
    elif damage == "linked":
        cell.new_extension_dict()
    source = tmp_path / "empty.dxf"
    doc.saveas(source)
    assert not suggested(source)
    with pytest.raises(ReviewError, match="overlapping"):
        issue_revision(source, *approve(source, ROWS), tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_unrelated_manual_preview_on_the_same_layout_remains_readable(tmp_path):
    doc = ezdxf.readfile(REGISTER)
    sheet = doc.layout("Register")
    loose = tuple(
        sheet.add_text("", dxfattribs={"height": 2, "insert": (300 + x, 50)}).dxf.handle
        for x in (0, 20, 60, 145)
    )
    source = tmp_path / "loose.dxf"
    doc.saveas(source)
    assert suggested(source) == ROWS
    preview, approval = approve(source, [loose])
    assert json.loads(preview)["destination"] == 1
    with pytest.raises(ReviewError, match="unique left and top"):
        issue_revision(source, preview, approval, tmp_path / "blocked")
    assert not (tmp_path / "blocked").exists()
