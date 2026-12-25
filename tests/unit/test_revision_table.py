"""Native source controls for read-only issue-row mapping and CLI replay."""

import json
from pathlib import Path

import ezdxf
import pytest
from pydantic import ValidationError

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.core.revision_table import replay_table, review_table
from cad_dxf_agent.models.revision_table import RevisionEntry, Selection

FIXTURES = Path(__file__).parents[1] / "fixtures"
SHEET = FIXTURES / "revision/title_blocks/sheets.dxf"
ROWS = [tuple(f"{tag}_{i}" for tag in ("REV", "DATE", "DESC", "BY")) for i in (1, 2, 3)]
GRID = [("7C", "7D", "7E", "7F"), ("80", "81", "82", "83")]
ENTRY = RevisionEntry(revision="C", date="2026-12-25", description="Updated pipe", initials="KP")


def choose(layout="A-101", target="4D", rows=ROWS, identity=None):
    return Selection(
        layout=layout, target=target, rows=rows, entry=ENTRY, template_identity=identity
    )


def test_same_block_rebinds_by_tag_and_preserves_history():
    original = SHEET.read_bytes()
    tables = review_table(SHEET).tables
    assert [(t.layout, t.target) for t in tables if t.suggested_rows == ROWS] == [
        ("A-101", "4D"),
        ("A-102", "5C"),
    ]
    first = review_table(SHEET, choose())
    second = review_table(SHEET, choose("A-102", "5C", identity=first.template.identity))
    assert first.template == second.template
    assert (first.destination, second.destination) == (2, 3)
    assert [c.handle for c in first.current[1]] == ["50", "53", "56", "59"]
    assert [c.handle for c in second.current[2]] == ["60", "63", "66", "69"]
    assert [c.text for c in second.current[1]] == ["B", "2026-11-12", "Field check", "KP"]
    with pytest.raises(ReviewError, match="layout"):
        review_table(SHEET, choose(target="5C"))
    assert SHEET.read_bytes() == original


def test_manual_grid_mapping_and_replay():
    preview = review_table(SHEET, choose("Grid", "text", GRID))
    assert preview.destination == 2
    assert [c.entity for c in preview.current[1]] == ["TEXT", "TEXT", "MTEXT", "TEXT"]
    saved = preview.model_dump(mode="json")
    saved["current"][0][0]["position"][2] = 0
    assert replay_table(SHEET, saved) == preview
    saved["current"][0][0]["position"][2] = False
    with pytest.raises(ReviewError, match="differs"):
        replay_table(SHEET, saved)


@pytest.mark.parametrize(
    ("rows", "reason"),
    [
        (ROWS[1:], "Include all numbered"),
        (ROWS[::-1], "Occupied row"),
        ([ROWS[0], ROWS[1], ROWS[1]], "Repeated field"),
        ([ROWS[0], ("REV_2", "DESC_2", "DATE_2", "BY_2"), ROWS[2]], "Map every numbered"),
        ([ROWS[0], ("REV_2", "DATE_2", "UNKNOWN", "BY_2"), ROWS[2]], "Missing description"),
    ],
)
def test_refuses_incomplete_or_reused_fields(rows, reason):
    report = review_table(SHEET, choose(rows=rows))
    assert report.destination is None and reason in " ".join(report.problems)


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("duplicate", "Duplicate revision"),
        ("partial", "partially occupied"),
        ("full", "table is full"),
        ("gap", "follows blank"),
        ("locked", "Locked layer Sheet"),
        ("cell", "Locked layer Seal"),
        ("protected", "Protected layer TITLE"),
        ("ambiguous", "Ambiguous revision"),
        ("array", "Block array"),
        ("field", "Field or extended"),
    ],
)
def test_native_refusals(tmp_path, case, reason):
    path = tmp_path / "review.dxf"
    doc = ezdxf.readfile(SHEET)
    ref = doc.entitydb["4D"]
    if case == "duplicate":
        ref.get_attrib("REV_1").dxf.text = " c "
    elif case == "partial":
        ref.get_attrib("BY_2").dxf.text = "KP"
    elif case in ("full", "gap"):
        for i in [2, 3] if case == "full" else [3]:
            for tag in ROWS[i - 1]:
                ref.get_attrib(tag).dxf.text = f"X{i}"
    elif case == "locked":
        doc.layers.get("Sheet").lock()
    elif case == "cell":
        ref.get_attrib("BY_2").dxf.layer = "Seal"
    elif case == "protected":
        doc.layers.new("TITLE")
        ref.dxf.layer = "TITLE"
    elif case == "ambiguous":
        ref.add_attrib("rev_2", "", (4, 5))
    elif case == "array":
        ref.grid((2, 2), (40, 50))
    elif case == "field":
        ref.get_attrib("BY_2").dxf.text = "%<field>%"
    doc.saveas(path)
    original = path.read_bytes()
    report = review_table(path, choose())
    assert report.destination is None and reason in " ".join(report.problems)
    assert path.read_bytes() == original


@pytest.mark.parametrize("selection", [choose(), choose("Grid", "text", GRID)])
def test_changed_template_and_stale_preview(tmp_path, selection):
    report = review_table(SHEET, selection)
    doc = ezdxf.readfile(SHEET)
    cell = (
        doc.entitydb["82"]
        if selection.target == "text"
        else doc.blocks.get("ISSUE_BOX").get_attdef("REV_2")
    )
    cell.dxf.insert = (20, 30, 0)
    path = tmp_path / "changed.dxf"
    doc.saveas(path)
    with pytest.raises(ReviewError, match="drawing changed"):
        replay_table(path, report.model_dump(mode="json"))
    mapped = review_table(
        path, selection.model_copy(update={"template_identity": report.template.identity})
    )
    assert mapped.destination is None and mapped.template is None
    assert "Template identity changed" in mapped.problems[0]


def test_unsupported_and_external_tables_are_inventory_only():
    path = SHEET.with_name("unsupported.dxf")
    tables = review_table(path).tables
    assert {t.kind for t in tables} == {"external", "native"}
    for t in tables:
        assert not t.suggested_rows and t.problems
        result = review_table(path, choose(t.layout, t.target))
        assert result.destination is None and t.problems[0] in result.problems


def test_real_sheet_date_is_not_a_revision_table():
    inventory = review_table(FIXTURES / "dxf_zoo/sourced/gds-api-cw750-details.dxf")
    blocks = [t for t in inventory.tables if t.block == "11x17"]
    assert {t.target for t in blocks} == {"9A0A", "B1DC", "B1FA", "B218"}
    assert all("DATE" in {c.key for c in t.cells} and not t.suggested_rows for t in blocks)


@pytest.mark.parametrize(
    ("key", "value"),
    [("date", "2026-02-29"), ("description", "{bad}"), ("initials", " "), ("revision", "%%C")],
)
def test_invalid_entry(key, value):
    with pytest.raises(ValidationError):
        RevisionEntry.model_validate({**ENTRY.model_dump(), key: value})


def test_cli_template_replay_refuses_changed_results_and_existing_files(tmp_path):
    cmd = ["revision-table", str(SHEET)]
    template = tmp_path / "template.json"
    preview = tmp_path / "preview.json"
    out = tmp_path / "verified.json"
    entry = ["--entry", *ENTRY.model_dump().values()]
    rows = [part for row in ROWS for part in ("--row", *row)]
    assert (
        main(
            cmd
            + [
                "--layout",
                "A-101",
                "--target",
                "4D",
                *rows,
                *entry,
                "--save-template",
                str(template),
            ]
        )
        == 0
    )
    reuse = cmd + ["--layout", "A-102", "--target", "5C", "--template", str(template), *entry]
    assert main(reuse + ["--output", str(preview)]) == 0
    saved = json.loads(preview.read_text())
    assert saved["destination"] == 3
    assert main(cmd + ["--verify", str(preview)]) == 0
    assert main(reuse + ["--output", str(preview)]) == 2
    assert json.loads(preview.read_text()) == saved
    preview.write_text(json.dumps({**saved, "destination": 2}))
    assert main(cmd + ["--verify", str(preview), "--output", str(out)]) == 2
    template.write_text(json.dumps({**saved["template"], "kind": "text"}))
    assert main(reuse + ["--output", str(out)]) == 2
    assert not out.exists()
