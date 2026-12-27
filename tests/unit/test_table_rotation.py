"""Native table cells are local to the rotated block and proxy matrix."""

import json
import math
import struct
from hashlib import sha256

import ezdxf
import pytest
from ezdxf.lldxf.types import DXFTag, DXFVertex
from ezdxf.proxygraphic import ProxyGraphicTypes as Command

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.native_table import read_native_table
from tests.unit.test_native_table import ISSUED, NATIVE
from tests.unit.test_table_graphics import cache, frame, read


def rotated(degrees):
    doc = ezdxf.readfile(ISSUED)
    entity = doc.entitydb["34"]
    entity.xtags.get_subclass("AcDbBlockReference").append(DXFTag(50, float(degrees)))
    header = entity.xtags.get_subclass("AcDbTable")
    angle = math.radians(degrees)
    header[header.tag_index(11)] = DXFVertex(11, (math.cos(angle), math.sin(angle), 0))
    return doc


def proxy(doc, angle, *, extra_text=False):
    data = bytearray(cache(True))
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    struct.pack_into("<6d", data, 16, c, -s, 0, 25, s, c)
    # Empty PUSH/POP after the actual text occurs in ODA output.
    identity = struct.pack("<16d", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
    data += frame(Command.PUSH_MATRIX, identity)
    if extra_text:
        data += cache(True)[144:-8]
    data += frame(Command.POP_MATRIX)
    struct.pack_into("<II", data, 0, len(data), 6 if extra_text else 5)
    entity = doc.entitydb["34"]
    entity.proxy_graphic = bytes(data)
    entity.xtags.get_subclass("AcDbEntity").append(DXFTag(160, len(data)))


@pytest.mark.parametrize("angle", [33, 90, 180, -90, 450, -1e-16])
def test_rotated_proxy_uses_local_addresses(angle):
    doc = rotated(angle)
    proxy(doc, angle)
    report = read(doc)
    assert report.graphics.rotation_degrees == (angle % 360) % 360
    assert report.graphics.block.checked == report.graphics.proxy.checked == 17
    assert not report.graphics.block.mismatches
    changed = next(m for m in report.graphics.proxy.mismatches if (m.row, m.column) == (3, 3))
    assert changed.found == ["Retiré"] and changed.sources == ["byte 144"]


@pytest.mark.parametrize("angle,extra", [(0, False), (-33, False), (33, True)])
def test_wrong_matrix_or_text_under_identity_is_unchecked(angle, extra):
    doc = rotated(33)
    proxy(doc, angle, extra_text=extra)
    graphics = read(doc).graphics
    assert graphics.block.checked == 17
    assert graphics.proxy.checked == 0 and graphics.proxy.warnings


@pytest.mark.parametrize(
    "change", ["angle", "direction", "missing", "scale", "tilt", "duplicate", "nan"]
)
def test_conflicting_rotation_cannot_claim_verified_graphics(change):
    doc = rotated(90)
    entity = doc.entitydb["34"]
    block = entity.xtags.get_subclass("AcDbBlockReference")
    tags = entity.xtags.get_subclass("AcDbTable")
    if change == "angle":
        block.pop()
    elif change == "direction":
        tags[tags.tag_index(11)] = DXFVertex(11, (1, 0, 0))
    elif change == "missing":
        del block[block.tag_index(10)]
    elif change == "scale":
        block.append(DXFTag(41, 2))
    elif change == "tilt":
        block.append(DXFVertex(210, (0, 1, 0)))
    elif change == "duplicate":
        block.append(block[-1])
    else:
        block[-1] = DXFTag(50, float("nan"))
    report = read(doc)
    assert report.rows[2][2].value == "Issued for review"
    assert report.graphics.rotation_degrees is None
    assert not report.graphics.block.checked and report.graphics.block.warnings


def test_rotated_comparison_and_archived_snapshot(tmp_path, capsys):
    doc = rotated(90)
    doc.entitydb["3C"].text = "Withdrawn"
    source = tmp_path / "turned.dxf"
    doc.saveas(source)
    saved = tmp_path / "review.json"
    old = read_native_table(
        doc.entitydb["34"], "A-301", sha256(source.read_bytes()).hexdigest(), version=4
    )
    assert not old.graphics.block.checked and "rotation_degrees" not in old.graphics.model_dump()
    cmd = ["revision-table", str(source)]

    saved.write_text(old.model_dump_json())
    assert main([*cmd, "--verify", str(saved)]) == 0
    assert "text unchecked" in capsys.readouterr().out
    saved = tmp_path / "comparison.json"
    pair = [*cmd, "--original", str(ISSUED)]
    assert main([*pair, *NATIVE, "--output", str(saved)]) == 0
    assert main([*pair, "--verify", str(saved)]) == 0
    out = capsys.readouterr().out
    assert "Table rotation 90°" in out and "Withdrawn" in out
    data = json.loads(saved.read_bytes())
    assert data["version"] == 6 and data["original_graphics"]["rotation_degrees"] == 0
    data["graphics"]["rotation_degrees"] = 0
    saved.write_text(json.dumps(data))
    assert main([*pair, "--verify", str(saved)]) == 2
