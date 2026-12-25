"""Issued graphics must survive a render with no driving geometry changes."""

from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.core import dimensions
from cad_dxf_agent.core.dimension_graphics import check_graphics
from cad_dxf_agent.core.plan_converter import drawing_digest

ROOT = Path(__file__).parents[1] / "fixtures/revision/dimensions"


def snapshot(doc):
    return [
        (key, entity.dxfattribs(), entity.get_reactors())
        for key, entity in doc.entitydb.items()
        if entity.is_alive
    ]


@pytest.mark.parametrize(
    "filename,driver,handles,reason",
    [
        ("shop.dxf", "7D", ["33", "6B", "7E"], "Saved style would change lines, arrows, labels"),
        ("styled.dxf", "79", ["33", "68", "7A"], None),
    ],
)
def test_no_op_rendering_is_isolated(filename, driver, handles, reason):
    path = ROOT / filename
    digest = drawing_digest(path)
    doc = ezdxf.readfile(path)
    before = snapshot(doc)
    for h in handles:
        assert check_graphics(doc.entitydb[h]) == reason
    result = dimensions.inspect_dimensions(doc, digest, edited=["31", driver])
    for row in result.dimensions:
        changes = [note for note in row.review if note.startswith("Saved style")]
        assert changes == ([reason] if reason and row.handle in handles else [])
    assert doc.entitydb[handles[1]].dxf.text == "FIELD"
    assert doc.layers.get("Survey").is_locked()
    assert before == snapshot(doc)
    assert drawing_digest(path) == digest


@pytest.mark.parametrize(
    "kind,field,value,category",
    [
        ("LINE", "start", (0, 1, 0), "lines"),
        ("LINE", "layer", "Survey", "lines"),
        ("INSERT", "xscale", 0.25, "arrows"),
        ("INSERT", "name", "other", "arrows"),
        ("MTEXT", "insert", (0, 2, 0), "labels"),
        ("MTEXT", "char_height", 0.25, "labels"),
        ("MTEXT", "text", "old", "labels"),
    ],
)
def test_mismatch_requires_review(kind, field, value, category):
    doc = ezdxf.readfile(ROOT / "styled.dxf")
    dim = doc.entitydb["33"]
    item = dim.get_geometry_block().query(kind).first
    if field == "text":
        item.text = value
    else:
        setattr(item.dxf, field, value)
    assert check_graphics(dim) == f"Saved style would change {category}"


def test_missing_block_renderer_failure_and_selection_budget(monkeypatch):
    doc = ezdxf.readfile(ROOT / "styled.dxf")
    dim = doc.entitydb["33"]
    dim.dxf.geometry = "*D999"
    assert check_graphics(dim) == "Missing dimension graphics"
    monkeypatch.setattr(dimensions, "MAX_CHECKS", 1)
    report = dimensions.inspect_dimensions(doc, "test", edited=["31"])
    assert any("limit reached" in item for item in report.dimensions[3].review)

    def fail(*args, **kwargs):
        raise ValueError("private renderer diagnostics")

    monkeypatch.setattr(ezdxf, "new", fail)
    assert check_graphics(doc.entitydb["68"]) == "Could not reproduce issued dimension graphics"
