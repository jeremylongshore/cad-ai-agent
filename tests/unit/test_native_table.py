"""Read native ACAD_TABLE data without treating stored text as writable DXF objects."""

import json
from hashlib import sha256

import ezdxf
import pytest
from ezdxf.entities.acad_table import read_acad_table_content
from ezdxf.lldxf.types import DXFTag

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.issue_revision import issue_revision
from cad_dxf_agent.core.native_table import compare_native, select_native
from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.core.revision_table import review_table
from tests.unit.test_issue_revision import SHEET, approved

ISSUED = SHEET.with_name("native-issued.dxf")
REVISED = SHEET.with_name("native-revised.dxf")
NATIVE = ["--layout", "A-301", "--target", "34", "--native"]


def table(path):
    return select_native(review_table(path), "A-301", "34")


def test_read_native_values_and_report_a_changed_history():
    first, second = table(ISSUED), table(REVISED)
    assert first.source_sha256 == sha256(ISSUED.read_bytes()).hexdigest()
    assert first.shape == second.shape == (5, 4)
    assert first.graphics_block == "*T1" and not first.extension_data
    for path, report in [(ISSUED, first), (REVISED, second)]:
        entity = ezdxf.readfile(path).entitydb["34"]
        assert read_acad_table_content(entity) == [[c.value for c in row] for row in report.rows]
    assert first.rows[0][1].kind == "merged" and first.rows[4][0].kind == "blank"
    diff = compare_native(first, second)
    assert (diff.original_sha256, diff.source_sha256) == (first.source_sha256, second.source_sha256)
    assert [(c.row, c.column, c.action) for c in diff.changes] == [
        (1, 2, "review"),
        (1, 3, "review"),
        (1, 4, "review"),
        (3, 3, "changed"),
        (4, 4, "cleared"),
        (5, 1, "filled"),
        (5, 2, "filled"),
        (5, 3, "filled"),
        (5, 4, "filled"),
    ]
    assert diff.changes[3].before.value == "Issued for review"
    assert diff.changes[3].after.value == "Issued for bid"
    assert diff.changes[4].before.value == "KP"
    assert diff.changes[7].after.value == "Valve relocated"
    assert {c.action for c in compare_native(first, first).changes} == {"review"}


def modified(tmp_path, mutate):
    doc = ezdxf.readfile(ISSUED)
    tags = doc.entitydb["34"].xtags.get_subclass("AcDbTable")
    mutate(tags)
    source = tmp_path / "modified.dxf"
    doc.saveas(source)
    return source


@pytest.mark.parametrize(
    "damage",
    [
        "header",
        "columns",
        "excess",
        "duplicate",
        "extra",
        "missing",
        "multiple",
        "huge",
        "missing-header",
    ],
)
def test_bad_dimensions_or_ambiguous_tags_cannot_shift_value_addresses(tmp_path, damage):
    def mutate(tags):
        if damage == "header":
            tags[tags.tag_index(91)] = DXFTag(91, 0)
        elif damage == "columns":
            tags[tags.tag_index(92)] = DXFTag(92, -1)
        elif damage == "excess":
            tags[tags.tag_index(91)] = DXFTag(91, 2000000000)
        elif damage == "duplicate":
            tags.insert(tags.tag_index(171), DXFTag(91, 5))
        elif damage == "extra":
            tags.append(DXFTag(171, 1))
        elif damage == "missing":
            del tags[tags.tag_index(171) : tags.tag_index(304) + 1]
        elif damage == "multiple":
            tags.insert(tags.tag_index(302), DXFTag(302, "duplicate"))
        elif damage == "huge":
            tags[tags.tag_index(302)] = DXFTag(302, "x" * 65537)
        else:
            del tags[tags.tag_index(91)]

    source = modified(tmp_path, mutate)
    report = review_table(source)
    native = next(t for t in report.tables if t.kind == "native")
    assert not native.native and not native.suggested_rows and native.problems
    with pytest.raises(ValueError, match="readable"):
        select_native(report, "A-301", "34")


@pytest.mark.parametrize(
    ("variant", "expected"),
    [
        ("field", "field"),
        ("block", "block"),
        ("mismatch", "conflict"),
        ("numeric", "display"),
        ("incomplete", "unknown"),
        ("expression", "field"),
    ],
)
def test_unresolved_content_is_never_compared_as_plain_text(tmp_path, variant, expected):
    def mutate(tags):
        if variant == "field":
            tags.insert(tags.tag_index(301), DXFTag(344, "AB"))
        elif variant == "block":
            tags[tags.tag_index(171)] = DXFTag(171, 2)
            tags.insert(tags.tag_index(301), DXFTag(340, "BE"))
        elif variant == "mismatch":
            tags[tags.tag_index(302)] = DXFTag(302, "other")
        elif variant == "numeric":
            tags[tags.tag_index(301) + 2] = DXFTag(90, 2)
        elif variant == "incomplete":
            del tags[tags.tag_index(304)]
        else:
            for code in (1, 302):
                tags[tags.tag_index(code)] = DXFTag(code, "%<field>%")

    result = table(modified(tmp_path, mutate))
    assert result.rows[0][0].kind == expected
    assert compare_native(table(ISSUED), result).changes[0].action == "review"


def test_legacy_chunk_order_and_empty_cells(tmp_path):
    def legacy(tags):
        tags[tags.tag_index(301) : tags.tag_index(304) + 1] = [
            DXFTag(2, "REV"),
            DXFTag(3, "ISI"),
            DXFTag(1, "ONS"),
        ]

    report = table(modified(tmp_path, legacy))
    assert report.rows[0][0].value == "REVISIONS"
    assert report.rows[4][0].kind == "blank"


def test_no_write_or_reinterpretation_of_native_data(tmp_path):
    original = ISSUED.read_bytes()
    saved, approval = approved(
        ISSUED, layout="A-301", target="34", rows=[("R5C1", "R5C2", "R5C3", "R5C4")]
    )
    assert json.loads(saved)["destination"] is None
    with pytest.raises(ReviewError, match="read-only"):
        issue_revision(ISSUED, saved, approval, tmp_path / "blocked")
    assert not list(tmp_path.iterdir()) and ISSUED.read_bytes() == original


def test_cli_replays_snapshot_or_rebuilds_comparison_from_both_originals(tmp_path, capsys):
    before = ["revision-table", str(ISSUED)]
    after = ["revision-table", str(REVISED)]
    snapshot = tmp_path / "before.json"
    changes = tmp_path / "delta.json"
    pair = ["--original", str(ISSUED)]
    assert main(before) == 0 and "5 × 4" in capsys.readouterr().out
    assert main([*before, *NATIVE, "--output", str(snapshot)]) == 0
    assert main([*before, "--verify", str(snapshot)]) == 0
    assert main([*after, "--verify", str(snapshot)]) == 2
    assert main([*after, *NATIVE, *pair, "--output", str(changes)]) == 0
    assert "R4C4 cleared" in capsys.readouterr().out
    assert main([*after, "--verify", str(changes)]) == 2
    assert main([*after, "--verify", str(changes), *pair]) == 0
    assert main([*before, "--verify", str(changes), *pair]) == 2
    report = json.loads(changes.read_bytes())
    report["changes"].pop(3)
    changes.write_text(json.dumps(report))
    assert main([*after, "--verify", str(changes), *pair]) == 2
    assert main([*before, *NATIVE, "--save-template", str(tmp_path / "template.json")]) == 2
    assert not (tmp_path / "template.json").exists()
