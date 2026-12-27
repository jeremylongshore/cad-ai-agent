"""The linked local grid is independent of the embedded cells and block."""

import json

import ezdxf
import pytest
from ezdxf.lldxf.types import DXFTag

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.native_table import compare_native, read_native_table
from tests.unit.test_native_table import ISSUED, NATIVE, table

LINKED = ISSUED.with_name("native-linked.dxf")


def test_stale_linked_text_without_a_change_to_embedded_history():
    before = LINKED.read_bytes()
    snapshot = table(LINKED)
    check = snapshot.graphics.linked
    assert check.handle == "4F" and check.checked == 17 and not check.warnings
    assert not snapshot.graphics.block.mismatches
    assert [(m.row, m.column, m.expected, m.found, m.sources) for m in check.mismatches] == [
        (3, 3, "Issued for review", ["Withdrawn"], ["stored"]),
        (4, 3, "Pipe clearance", ["Prior route"], ["displayed"]),
        (5, 1, "", ["C"], ["displayed"]),
    ]
    comparison = compare_native(snapshot, table(ISSUED))
    assert comparison.original_graphics.linked == check and comparison.graphics.linked is None
    assert all(c.action == "review" for c in comparison.changes)
    assert LINKED.read_bytes() == before


def linked(doc):
    return read_native_table(doc.entitydb["34"], "A-301", "a" * 64).graphics.linked


def data(doc):
    return doc.entitydb["4F"].xtags.get_subclass("AcDbLinkedTableData")


@pytest.mark.parametrize(
    "problem",
    [
        "wrong owner",
        "dangling",
        "wrong type",
        "second pointer",
        "width",
        "rows",
        "row width",
        "cell",
        "truncated",
        "extra",
    ],
)
def test_bad_link_or_grid_keeps_visible_checks_but_never_partial_linked_counts(problem):
    doc = ezdxf.readfile(LINKED)
    tags = data(doc)
    record = doc.entitydb["34"].get_extension_dict()["ACAD_XREC_ROUNDTRIP"]
    if problem == "wrong owner":
        doc.entitydb["4F"].dxf.owner = "34"
    elif problem in ("dangling", "wrong type"):
        record.tags[1] = DXFTag(360, "3C" if problem == "wrong type" else "ABCD")
    elif problem == "second pointer":
        record.tags.append(record.tags[1])
    elif problem == "width":
        tags[1] = DXFTag(90, 5)
    elif problem == "rows":
        tags[tags.tag_index(91)] = DXFTag(91, 4)
    elif problem == "row width":
        tags[tags.tag_index(301) + 2] = DXFTag(90, 3)
    elif problem == "cell":
        del tags[next(i for i, t in enumerate(tags) if t.value == "TABLECELL_END")]
    elif problem == "truncated":
        del tags[-2:]
    else:
        tags.append(DXFTag(301, "ROW"))
    graphics = read_native_table(doc.entitydb["34"], "A-301", "a" * 64).graphics
    assert graphics.block.checked == 17
    check = graphics.linked
    assert check.checked == 0 and check.warnings and not check.mismatches


@pytest.mark.parametrize("replacement", [(1, "%<external>%"), (90, 2), (95, 2), (300, "%other")])
def test_field_nontext_multiple_or_unsupported_content_is_never_plain(replacement):
    doc = ezdxf.readfile(LINKED)
    tags = data(doc)
    pos = next(i for i, t in enumerate(tags) if t.value == "Withdrawn")
    offset = {1: 0, 90: -1, 95: -7, 300: 2}[replacement[0]]
    assert tags[pos + offset].code == replacement[0]
    tags[pos + offset] = DXFTag(*replacement)
    check = linked(doc)
    assert check.checked == 16 and check.warnings
    assert [(m.row, m.column) for m in check.mismatches] == [(4, 3), (5, 1)]


def test_linked_text_replay_and_older_snapshot(tmp_path, capsys):
    cmd = ["revision-table", str(LINKED)]
    assert main([*cmd, "--verify", str(ISSUED.with_name("native-linked-v3.json"))]) == 0
    old = capsys.readouterr().out
    assert "predates the linked content check" in old and "Withdrawn" not in old
    out = tmp_path / "linked.json"
    assert main([*cmd, *NATIVE, "--output", str(out)]) == 0
    assert "Linked content 4F · 17 cells checked · 3 differences" in capsys.readouterr().out
    assert main([*cmd, "--verify", str(out)]) == 0
    report = json.loads(out.read_bytes())
    report["graphics"]["linked"]["mismatches"].pop()
    out.write_text(json.dumps(report))
    assert main([*cmd, "--verify", str(out)]) == 2


def test_pre_2007_has_only_the_stored_string():
    doc = ezdxf.readfile(LINKED)
    tags = data(doc)
    pos = next(i for i, t in enumerate(tags) if t.value == "Withdrawn")
    del tags[pos + 1 : pos + 5]
    del tags[pos - 2]
    check = linked(doc)
    assert check.checked == 17
    assert check.mismatches[0].found == ["Withdrawn"]
    assert check.mismatches[0].sources == ["stored"]


@pytest.mark.parametrize("storage,checked", [(0, 17), (1, 16)])
def test_roundtrip_string_flags_and_explicit_empty_are_distinct(storage, checked):
    doc = ezdxf.readfile(LINKED)
    tags = data(doc)
    idx = next(i for i, t in enumerate(tags) if t.value == "Withdrawn")
    tags[idx - 2] = DXFTag(93, 0)
    idx = next(i for i, t in enumerate(tags) if t.value == "C")
    tags[idx - 2 : idx + 4] = [
        DXFTag(k, v) for k, v in [(93, 1), (90, storage), (91, 0), (94, 0), (300, ""), (302, "")]
    ]
    result = linked(doc)
    assert result.checked == checked
    assert bool(result.warnings) == bool(storage)
    assert [(m.row, m.column) for m in result.mismatches] == [(3, 3), (4, 3)]


def test_zero_flag_uppercase_after_dwg_conversion_preserves_v3_interpretation():
    doc = ezdxf.readfile(LINKED)
    for tags in (data(doc), doc.entitydb["34"].xtags.get_subclass("AcDbTable")):
        idx = next(i for i, t in enumerate(tags) if t.value == "Pipe clearance")
        tags[idx - 2] = DXFTag(93, 0)
        tags[idx + 2] = DXFTag(300, "%tc1")
        tags[idx + 3] = DXFTag(302, "PIPE CLEARANCE")
    doc.entitydb["40"].text = "PIPE CLEARANCE"
    table = doc.entitydb["34"]
    old = read_native_table(table, "A-301", "a" * 64, version=3)
    assert old.rows[3][2].kind == "unsupported" and old.graphics.linked is None
    current = read_native_table(table, "A-301", "a" * 64)
    assert current.rows[3][2].kind == "formatted"
    assert not current.graphics.block.mismatches
    assert current.graphics.linked.checked == 17
    assert [m.row for m in current.graphics.linked.mismatches] == [3, 5]
