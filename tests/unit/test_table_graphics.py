"""Independent cache and block text can change without any embedded cell edit."""

import json
import struct

import ezdxf
import pytest
from ezdxf.lldxf.types import DXFTag
from ezdxf.proxygraphic import ProxyGraphicTypes as Command

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.native_table import compare_native, read_native_table
from tests.unit.test_native_table import ISSUED, NATIVE, REVISED, table


def read(doc):
    return read_native_table(doc.entitydb["34"], "A-301", "a" * 64)


def test_true_layer_merged_title_and_blank_slots():
    snapshot = table(ISSUED)
    assert snapshot.version == 6
    graphics = snapshot.graphics
    assert graphics.layer == "Revisions" and graphics.locked
    assert graphics.block.checked == 17
    assert not graphics.block.mismatches and not graphics.block.warnings
    assert graphics.proxy is None
    doc = ezdxf.readfile(ISSUED)
    doc.entitydb["35"].dxf.insert = (100, -5, 0)
    assert read(doc).graphics == graphics
    doc.layers.get("Revisions").unlock()
    doc.layers.get("Revisions").off()
    result = read(doc).graphics
    assert result.locked is False and "hidden" in result.warnings[0]


@pytest.mark.parametrize("change", ["stale", "missing", "duplicate", "moved", "seam", "hidden"])
def test_block_graphics_disagree_with_unchanged_cells(change):
    doc = ezdxf.readfile(ISSUED)
    current = doc.entitydb["3C"]
    block = doc.blocks["*T1"]
    if change == "stale":
        current.text = "Withdrawn"
    elif change == "missing":
        block.delete_entity(current)
    elif change == "duplicate":
        block.add_entity(current.copy())
    elif change == "moved":
        current.dxf.insert = (102, -45, 0)
    elif change == "seam":
        current.dxf.insert = (100, -25, 0)
    else:
        current.dxf.invisible = 1
    result = compare_native(table(ISSUED), read(doc))
    assert all(c.action == "review" for c in result.changes)
    assert not result.original_graphics.block.mismatches
    check = result.graphics.block
    if change == "hidden":
        assert "Hidden" in check.warnings[0]
        return
    first = check.mismatches[0]
    assert (first.row, first.column, first.expected) == (3, 3, "Issued for review")
    if change == "stale":
        assert first.found == ["Withdrawn"] and first.sources == ["3C"]
        assert "Block · 17 cells checked · 1 difference" in result.graphics.lines()
    elif change == "duplicate":
        assert first.found == ["Issued for review"] * 2
        assert len(set(first.sources)) == 2
    else:
        assert first.found == []
    if change == "moved":
        second = check.mismatches[1]
        assert (second.row, second.column, second.sources) == (5, 3, ["3C"])
        assert not second.expected
    if change == "seam":
        assert "boundary" in check.warnings[0]


@pytest.mark.parametrize(
    "code,value", [(343, "FF"), (141, 0), (142, float("nan")), (175, 9999), (176, 2)]
)
def test_bad_geometry_preserves_embedded_history(code, value):
    doc = ezdxf.readfile(ISSUED)
    tags = doc.entitydb["34"].xtags.get_subclass("AcDbTable")
    tags[tags.tag_index(code)] = DXFTag(code, value)
    result = read(doc)
    assert result.rows == table(ISSUED).rows
    assert not result.graphics.block.checked and result.graphics.block.warnings


def frame(code, data=b""):
    return struct.pack("<II", len(data) + 8, code) + data


def cache(unicode, tx=25):
    matrix = struct.pack("<16d", 1, 0, 0, tx, 0, 1, 0, 90, 0, 0, 1, 0, 0, 0, 0, 1)
    anchor = struct.pack("<9d", 102, -25, 0, 0, 0, 1, 1, 0, 0)
    text = "Retiré\0".encode("utf-16le" if unicode else "cp1252")
    text += bytes(-len(text) % 4)
    code = Command.UNICODE_TEXT2 if unicode else Command.TEXT2
    data = frame(Command.PUSH_MATRIX, matrix)
    data += frame(code, anchor + text + bytes(96))
    data += frame(Command.POP_MATRIX)
    return struct.pack("<II", len(data) + 8, 3) + data


def with_proxy(data):
    doc = ezdxf.readfile(ISSUED)
    entity = doc.entitydb["34"]
    entity.proxy_graphic = data
    entity.xtags.get_subclass("AcDbEntity").append(DXFTag(160, len(data)))
    return read(doc).graphics


@pytest.mark.parametrize("unicode", [True, False])
def test_cache_checks_text_at_its_own_address_and_identifies_frame(unicode):
    graphics = with_proxy(cache(unicode))
    assert not graphics.block.mismatches
    assert graphics.proxy.checked == 17
    changed = next(d for d in graphics.proxy.mismatches if (d.row, d.column) == (3, 3))
    assert changed.expected == "Issued for review"
    assert changed.found == ["Retiré"] and changed.sources == ["byte 144"]


@pytest.mark.parametrize(
    "bad",
    [
        b"truncated",
        cache(True, tx=100),
        cache(True)[:-8],
        cache(True)[:8] + bytes(4) + cache(True)[12:],
        cache(True)[:12] + struct.pack("<I", 9999) + cache(True)[16:],
        cache(True)[:144] + struct.pack("<I", 2**32 - 1) + cache(True)[148:],
        cache(True)[:-4] + struct.pack("<I", Command.PUSH_MATRIX),
    ],
)
def test_incomplete_or_transformed_cache_never_claims_a_match(bad):
    graphics = with_proxy(bad)
    assert graphics.block.checked == 17
    assert graphics.proxy.checked == 0 and graphics.proxy.warnings


def test_replay_old_evidence_and_reject_tampered_graphics(tmp_path, capsys):
    before = ["revision-table", str(ISSUED)]
    pair = ["revision-table", str(REVISED), "--original", str(ISSUED)]
    for args, name in [(before, "native-v1.json"), (pair, "native-comparison-v1.json")]:
        assert main([*args, "--verify", str(ISSUED.with_name(name))]) == 0
        assert "Version 1 covers embedded values only" in capsys.readouterr().out
    path = tmp_path / "stale.dxf"
    path.write_bytes(ISSUED.read_bytes().replace(b"Issued for review", b"Withdrawn", 1))
    saved = tmp_path / "diff.json"
    args = ["revision-table", str(path), "--original", str(ISSUED)]
    assert main([*args, *NATIVE, "--output", str(saved)]) == 0
    assert "Withdrawn" in capsys.readouterr().out
    assert main([*args, "--verify", str(saved)]) == 0
    evidence = json.loads(saved.read_bytes())
    assert evidence["version"] == 6
    evidence["graphics"]["block"]["mismatches"] = []
    saved.write_text(json.dumps(evidence))
    assert main([*args, "--verify", str(saved)]) == 2


def test_plot_warning_is_independent_of_text_and_retains_v5_replay(tmp_path, capsys):
    from hashlib import sha256

    doc = ezdxf.readfile(ISSUED)
    doc.layers.new("Nonprinting").dxf.plot = 0
    doc.entitydb["3C"].dxf.layer = "Nonprinting"
    source = tmp_path / "nonprinting.dxf"
    doc.saveas(source)
    old = read_native_table(
        doc.entitydb["34"], "A-301", sha256(source.read_bytes()).hexdigest(), version=5
    )
    assert "plot_issue" not in old.graphics.model_dump()
    saved = tmp_path / "report.json"
    saved.write_text(old.model_dump_json())
    cmd = ["revision-table", str(source)]
    assert main([*cmd, "--verify", str(saved)]) == 0
    assert "predates layer plot checks" in capsys.readouterr().out
    pair = [*cmd, "--original", str(ISSUED)]
    saved.unlink()
    assert main([*pair, *NATIVE, "--output", str(saved)]) == 0
    assert main([*pair, "--verify", str(saved)]) == 0
    report = json.loads(saved.read_bytes())
    assert "plot_issue" not in report["original_graphics"]
    assert report["graphics"]["block"] == report["original_graphics"]["block"]
    warning = report["graphics"].pop("plot_issue")
    assert warning == "Layer Nonprinting does not plot (MTEXT 3C)"
    assert "Layer Nonprinting does not plot" in capsys.readouterr().out
    saved.write_text(json.dumps(report))
    assert main([*pair, "--verify", str(saved)]) != 0
