"""Keep typed ACAD_TABLE storage separate from its cached display and graphics."""

import json

import ezdxf
import pytest
from ezdxf.lldxf.types import DXFTag

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.native_table import compare_native, read_native_table
from tests.unit.test_native_table import ISSUED, NATIVE, table

FORMATTED = ISSUED.with_name("native-format.dxf")


def test_text_format_and_conflict_are_distinct_and_read_only():
    result = table(FORMATTED)
    assert result.version == 6
    valid = result.rows[2][2]
    assert valid.kind == "formatted" and valid.value == "ISSUED FOR REVIEW"
    assert valid.record.model_dump() == {
        "raw": "Issued for review",
        "raw_group": 1,
        "format_code": "%tc1",
        "flags": 4,
        "empty": False,
        "storage": 4,
        "units": 0,
    }
    conflict = result.rows[3][2]
    assert conflict.kind == "conflict" and conflict.record.raw == "Pipe clearance"
    assert conflict.value == "WITHDRAWN"
    zero, empty, other, field = result.rows[4]
    assert zero.kind == "display" and zero.record.raw == "0" and not zero.record.empty
    assert empty.kind == "empty" and empty.record.raw is None and empty.record.empty
    assert zero.record.storage == empty.record.storage == 1
    assert other.kind == "unsupported" and other.record.format_code == "%custom"
    assert field.kind == "field" and field.record.raw == "%<Ref>%"
    assert all(c.action == "review" for c in compare_native(table(ISSUED), result).changes)
    assert not result.graphics.block.mismatches and result.graphics.block.checked == 12
    doc = ezdxf.readfile(FORMATTED)
    doc.entitydb["3C"].text = "Issued for review"
    changed = read_native_table(doc.entitydb["34"], "A-301", "b" * 64)
    (diff,) = changed.graphics.block.mismatches
    assert (diff.row, diff.column, diff.expected, diff.sources) == (3, 3, valid.value, ["3C"])


@pytest.mark.parametrize(
    ("code", "value", "kind"),
    [
        (1, "Straße", "unsupported"),
        (1, "%<ignored>%", "field"),
        (302, "%<ignored>%", "field"),
        (300, "%tc2", "unsupported"),
        (300, "", "conflict"),
        (94, 8, "unsupported"),
        (93, 5, "conflict"),
        (93, 6, "unsupported"),
    ],
)
def test_never_guess_locale_field_or_unknown_format(code, value, kind):
    doc = ezdxf.readfile(FORMATTED)
    tags = doc.entitydb["34"].xtags.get_subclass("AcDbTable")
    start = next(i for i, t in enumerate(tags) if t.value == "Issued for review")
    start -= 3
    tags[tags.tag_index(code, start)] = DXFTag(code, value)
    cell = read_native_table(doc.entitydb["34"], "A-301", "b" * 64).rows[2][2]
    assert cell.kind == kind and not cell.is_plain


def test_v2_replays_old_conflict_and_v3_rejects_changed_raw_text(tmp_path, capsys):
    for drawing, filename in [(ISSUED, "native-v2.json"), (FORMATTED, "native-format-v2.json")]:
        assert (
            main(["revision-table", str(drawing), "--verify", str(ISSUED.with_name(filename))]) == 0
        )
        assert "Version 2 predates" in capsys.readouterr().out
    pair = ["revision-table", str(FORMATTED), "--original", str(ISSUED)]
    assert main([*pair, "--verify", str(ISSUED.with_name("native-comparison-v2.json"))]) == 0
    assert "[conflict] ISSUED FOR REVIEW" in capsys.readouterr().out
    out = tmp_path / "changes.json"
    assert main([*pair, *NATIVE, "--output", str(out)]) == 0
    assert "[formatted] ISSUED FOR REVIEW" in capsys.readouterr().out
    assert main([*pair, "--verify", str(out)]) == 0
    original = json.loads(out.read_bytes())
    assert original["version"] == 6
    for key, value in [("raw", "ISSUED FOR REVIEW"), ("empty", True), ("format_code", "")]:
        report = json.loads(out.read_bytes())
        report["changes"][3]["after"]["record"][key] = value
        altered = tmp_path / (key + ".json")
        altered.write_text(json.dumps(report))
        assert main([*pair, "--verify", str(altered)]) == 2
