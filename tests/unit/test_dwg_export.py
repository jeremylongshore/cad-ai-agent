"""A successful converter process is insufficient evidence for an edited DWG."""

from pathlib import Path

import ezdxf
import pytest
from ezdxf.addons import odafc
from ezdxf.lldxf.types import DXFTag

from cad_dxf_agent.core.dwg_export import TableExportError, export_dwg
from tests.unit.test_native_table import ISSUED, REVISED
from tests.unit.test_table_content import LINKED, data, linked
from tests.unit.test_table_graphics import cache


@pytest.fixture
def converter(monkeypatch):
    calls = []

    def write(doc, filename):
        calls.append(Path(filename))
        Path(filename).write_bytes(b"adapter output")

    monkeypatch.setattr(odafc, "export_dwg", write)
    monkeypatch.setattr(odafc, "readfile", lambda name: pytest.fail("unexpected DWG read"))
    return calls


def test_no_readback_without_native_tables(converter, tmp_path):
    output = tmp_path / "result.dwg"
    export_dwg(ISSUED.with_name("sheets.dxf"), output)
    assert converter == [output]


def test_existing_conflict_is_not_silently_normalized(converter, tmp_path):
    with pytest.raises(TableExportError, match="R3C3"):
        export_dwg(LINKED, tmp_path / "result.dwg")
    assert not converter


def test_reopen_staged_file_without_requiring_identical_value_flags(
    converter, monkeypatch, tmp_path
):
    staged = tmp_path / "issued sheet.dwg"
    original = ISSUED.read_bytes()

    def reopen(filename):
        assert converter == [staged] and Path(filename) == staged
        assert staged.read_bytes() == b"adapter output"
        doc = ezdxf.readfile(ISSUED)
        tags = doc.entitydb["34"].xtags.get_subclass("AcDbTable")
        for i, tag in enumerate(tags):
            if tag == (301, "CELL_VALUE") and tags[i + 1] == (93, 2):
                tags[i + 1] = DXFTag(93, 0)
        return doc

    monkeypatch.setattr(odafc, "readfile", reopen)
    export_dwg(ISSUED, staged)
    assert ISSUED.read_bytes() == original


@pytest.mark.parametrize(
    "change",
    ["lost", "renamed", "width", "unlocked", "hidden", "units", "block", "proxy", "value", "link"],
)
def test_withhold_changed_table(change, converter, monkeypatch, tmp_path):
    doc = ezdxf.readfile({"value": REVISED, "link": LINKED}.get(change, ISSUED))
    entity = doc.entitydb["34"]
    if change == "lost":
        doc.layout("A-301").delete_entity(entity)
    elif change == "renamed":
        doc.layouts.rename("A-301", "Another")
    elif change == "width":
        tags = entity.xtags.get_subclass("AcDbTable")
        tags[tags.tag_index(142)] = DXFTag(142, 51.0)
    elif change == "unlocked":
        doc.layers.get("Revisions").unlock()
    elif change == "hidden":
        doc.entitydb["3C"].dxf.invisible = 1
    elif change == "units":
        doc.units = 6
    elif change == "block":
        doc.entitydb["3C"].text = "Withdrawn"
    elif change == "proxy":
        entity.proxy_graphic = cache(True)
        entity.xtags.get_subclass("AcDbEntity").append(DXFTag(160, len(entity.proxy_graphic)))
    monkeypatch.setattr(odafc, "readfile", lambda name: doc)
    path = tmp_path / "drawing.dwg"
    with pytest.raises(
        TableExportError, match="R3C3" if change in ("block", "value", "link") else "table"
    ):
        export_dwg(ISSUED, path)
    assert converter == [path]


def test_equal_count_cannot_hide_a_new_unchecked_cell(converter, monkeypatch, tmp_path):
    def partial(unsupported):
        doc = ezdxf.readfile(LINKED)
        tags = data(doc)
        for i, tag in enumerate(tags):
            if tag.value == "Withdrawn":
                tags[i] = DXFTag(1, "Issued for review")
            elif tag.value == "Prior route":
                tags[i] = DXFTag(302, "Pipe clearance")
        idx = next(i for i, tag in enumerate(tags) if tag.value == "C")
        tags[idx - 2 : idx + 4] = [
            DXFTag(k, v) for k, v in [(93, 1), (90, 0), (91, 0), (94, 0), (300, ""), (302, "")]
        ]
        idx = next(i for i, tag in enumerate(tags) if tag == (1, unsupported))
        tags[idx - 1] = DXFTag(90, 1)
        check = linked(doc)
        assert check.checked == 16 and not check.mismatches
        return doc

    source = tmp_path / "partial.dxf"
    original = partial("Pipe clearance")
    original.saveas(source)
    monkeypatch.setattr(odafc, "readfile", lambda name: original)
    export_dwg(source, tmp_path / "unchanged.dwg")
    shifted = partial("Issued for review")
    monkeypatch.setattr(odafc, "readfile", lambda name: shifted)
    with pytest.raises(TableExportError, match="display data"):
        export_dwg(source, tmp_path / "shifted.dwg")


def test_date_display_must_survive_with_the_typed_value(converter, monkeypatch, tmp_path):
    from ezdxf.lldxf.types import DXFBinaryTag

    doc = ezdxf.readfile(ISSUED)
    tags = doc.entitydb["34"].xtags.get_subclass("AcDbTable")
    tags[-7:-4] = [DXFTag(93, 0), DXFTag(90, 8), DXFBinaryTag(310, bytes(16))]
    tags[-2] = DXFTag(302, "11/15/2024")
    source = tmp_path / "date.dxf"
    doc.saveas(source)
    monkeypatch.setattr(odafc, "readfile", lambda name: doc)
    export_dwg(source, tmp_path / "same.dwg")
    tags[-2] = DXFTag(302, "11/14/2024 18:00")
    with pytest.raises(TableExportError, match="R5C4"):
        export_dwg(source, tmp_path / "shift.dwg")


@pytest.mark.parametrize("change", ["none", "rotated again", "wrong proxy", "wrong direction"])
def test_rotated_delivery_requires_consistent_placement(change, converter, monkeypatch, tmp_path):
    from tests.unit.test_table_rotation import proxy, rotated

    source = tmp_path / "turned.dxf"
    doc = rotated(90)
    if change == "wrong direction":
        doc.entitydb["34"].xtags.get_subclass("AcDbBlockReference").pop()
    doc.saveas(source)
    reopened = rotated(180 if change == "rotated again" else 90)
    if change == "wrong proxy":
        proxy(reopened, 0)
    monkeypatch.setattr(odafc, "readfile", lambda name: reopened)
    target = tmp_path / "result.dwg"
    if change == "none":
        export_dwg(source, target)
    else:
        with pytest.raises(TableExportError, match="native table|Native table"):
            export_dwg(source, target)
    assert converter == ([] if change == "wrong direction" else [target])


@pytest.mark.parametrize("stage", ["source", "reopened"])
@pytest.mark.parametrize("part", ["table", "label", "hidden"])
def test_nonprinting_content_blocks_even_when_values_agree(
    stage, part, converter, monkeypatch, tmp_path
):
    source = tmp_path / "source.dxf"
    doc = ezdxf.readfile(ISSUED)
    if part == "table":
        doc.layers.get("Revisions").dxf.plot = 0
        reason = "Layer Revisions does not plot"
    elif part == "label":
        doc.layers.new("Draft").dxf.plot = 0
        doc.entitydb["3C"].dxf.layer = "Draft"
        reason = "Layer Draft does not plot"
    else:
        doc.entitydb["3C"].dxf.invisible = 1
        reason = "Hidden entity"
    doc.saveas(source)
    monkeypatch.setattr(odafc, "readfile", lambda _: doc)
    destination = tmp_path / "staged.dwg"
    with pytest.raises(TableExportError, match=reason):
        export_dwg(source if stage == "source" else ISSUED, destination)
    assert converter == ([] if stage == "source" else [destination])
