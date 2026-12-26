"""Native dimension evidence. The editable line and locked survey coincide exactly."""

import json
from pathlib import Path

import ezdxf
import pytest
from ezdxf.lldxf.types import DXFTag

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.dimensions import inspect_dimensions
from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.core.plan_converter import drawing_digest
from cad_dxf_agent.core.preview_builder import EditPreviewBuilder
from cad_dxf_agent.llm.response_builder import ResponseBuilder
from cad_dxf_agent.models.dimensions import ReviewerMapping
from cad_dxf_agent.models.plan_schema import EditAction, EditActionType, EditPlan

ROOT = Path(__file__).parents[1] / "fixtures/revision"
SHOP = ROOT / "dimensions/shop.dxf"


def rows(report):
    return {r.handle: r for r in report.dimensions}


def test_native_sources_ignore_coincident_geometry():
    doc = ezdxf.readfile(SHOP)
    assert not doc.audit().has_errors
    report = inspect_dimensions(doc, drawing_digest(SHOP), edited=["31", "7d"])
    by = rows(report)
    assert report.units == "Millimeters"
    assert by["33"].sources == ["31"] and by["33"].impact == "affected"
    assert by["33"].definition_points["defpoint3"] == (120, 0, 0)
    assert by["33"].style == "Shop" and by["33"].precision == 2
    assert by["33"].unit_format == 2 and by["33"].scale == 1
    assert by["49"].sources == ["32"] and by["49"].impact == "unrelated"
    assert doc.layers.get("Survey").is_locked()
    assert by["5B"].relation == "detached" and by["5B"].impact == "unknown"
    assert by["6B"].text == "FIELD" and "Manual dimension text" in by["6B"].review
    assert by["7E"].kind == "aligned" and by["7E"].precision == 3 and by["7E"].impact == "affected"
    assert [(p.handle, p.endpoint) for p in by["7E"].associations[0].endpoints] == [
        ("7D", "start"),
        ("7D", "end"),
    ]
    assert by["90"].layout == "Layout1" and not by["90"].sources


@pytest.mark.parametrize(
    "code,value", [(90, 1), (70, 1), (72, 3), (331, "DEAD"), (331, "7D"), (75, 1)]
)
def test_broken_sources(code, value):
    doc = ezdxf.readfile(SHOP)
    doc.entitydb["48"].xtags.get_subclass("AcDbDimAssoc").update(DXFTag(code, value))
    line = rows(inspect_dimensions(doc, "test"))["33"]
    assert line.relation == "broken" and line.review and line.impact == "unknown"


def test_conflicting_associations_and_orphan():
    doc = ezdxf.readfile(SHOP)
    other = doc.entitydb["5A"].xtags.get_subclass("AcDbDimAssoc")
    other.update(DXFTag(330, "33"))
    by = rows(inspect_dimensions(doc, "test", edited=["32"]))
    assert by["33"].relation == "ambiguous" and by["33"].sources == ["31", "32"]
    assert by["33"].changed_sources == ["32"]
    assert by["49"].relation == "broken"
    other.update(DXFTag(330, "DEAD"))
    doc.entitydb["49"].get_extension_dict().discard("ACAD_DIMASSOC")
    assert "5A" in inspect_dimensions(doc, "test").unassigned_associations


def test_changed_definition_and_unrendered_graphics():
    doc = ezdxf.readfile(SHOP)
    doc.entitydb["33"].dxf.defpoint2 = (0, 0, 2)
    doc.entitydb["49"].dxf.geometry = "*D12345"
    doc.entitydb["7E"].dxf.layer = "Survey"
    by = rows(inspect_dimensions(doc, "test"))
    assert by["33"].relation == "broken"
    assert "Missing dimension graphics" in by["49"].review
    assert "Missing or locked dimension layer" in by["7E"].review


def test_uncommon_native_associations():
    doc = ezdxf.readfile(ROOT / "nasty/uncommon_entities/master.dxf")
    report = inspect_dimensions(doc, "test", deleted=["32F"], edited=["361"])
    by = rows(report)
    assert by["330"].impact == "deleted" and by["330"].relation == "unsupported"
    assert by["330"].sources == ["32F"]
    assert by["394"].kind == "angular" and by["394"].impact == "affected"
    assert by["394"].review[0] == "Unsupported angular dimension"
    assert by["394"].associations[0].flags == 15
    assert by["479"].kind == "ordinate" and by["479"].review
    assert not report.unassigned_associations


@pytest.mark.parametrize(
    ("action", "params", "impact"),
    [
        ("delete_entity", {}, "deleted"),
        ("move_entity", {"dx": 2, "dy": 3}, "affected"),
        ("rotate_entity", {"angle": 90}, "affected"),
        ("mirror_entity", {"axis": "x", "value": 3}, "affected"),
        ("scale_entity", {"factor": 1.5}, "affected"),
        ("copy_entity", {"dx": 10, "dy": 2}, "linked"),
    ],
)
def test_rehearsal(action, params, impact):
    before = drawing_digest(SHOP)
    plan = EditPlan(
        source_sha256=before,
        actions=[EditAction(action_type=EditActionType(action), target_handle="31", params=params)],
    )
    preview = EditPreviewBuilder(load_dxf(SHOP)).build(plan, source_path=SHOP)
    assert preview.status == ("ready" if action == "copy_entity" else "blocked"), preview.summary
    assert rows(preview.dimension_report)["33"].impact == impact
    assert preview.warnings
    response = ResponseBuilder.structured_preview(preview=preview)
    assert response.data["dimension_report"] == preview.dimension_report.model_dump()
    assert drawing_digest(SHOP) == before
    assert ezdxf.readfile(SHOP).entitydb["31"].dxf.start == (0, 0, 0)


def mapping():
    return ReviewerMapping(
        source_sha256=drawing_digest(SHOP),
        choices=[
            {
                "layout": "Model",
                "dimension": "5B",
                "points": [
                    {"handle": "31", "endpoint": "start"},
                    {"handle": "31", "endpoint": "end"},
                ],
            }
        ],
    )


def test_explicit_mapping_and_replay(tmp_path):
    source = tmp_path / "mapping.json"
    source.write_text(mapping().model_dump_json())
    output = tmp_path / "report.json"
    argv = ["dimensions", str(SHOP), "--edit", "31", "--mapping", str(source)]
    assert main([*argv, "--output", str(output)]) == 0
    result = json.loads(output.read_text())
    row = result["dimensions"][2]
    assert row["relation"] == "mapped" and row["impact"] == "affected"
    assert "No native association" in row["review"]
    assert main([*argv, "--verify", str(output)]) == 0
    assert main([*argv, "--delete", "31", "--verify", str(output)]) == 2
    result["dimensions"][2]["definition_points"]["defpoint2"][0] = False
    output.write_text(json.dumps(result))
    assert main([*argv, "--verify", str(output), "--output", str(tmp_path / "bad.json")]) == 2
    assert not (tmp_path / "bad.json").exists()
    assert main([*argv, "--edit", "DEAD"]) == 2


@pytest.mark.parametrize("case", ["swapped", "sheet", "live", "duplicate", "hash", "other"])
def test_invalid_choices(case):
    choice = mapping()
    pick = choice.choices[0]
    if case == "swapped":
        pick.points = pick.points[::-1]
    if case == "sheet":
        pick.dimension = "90"
        pick.layout = "Layout1"
    if case == "live":
        pick.dimension = "33"
    if case == "duplicate":
        choice.choices.append(pick)
    if case == "hash":
        choice.source_sha256 = "other"
    if case == "other":
        pick.dimension = "DEAD"
    with pytest.raises(ValueError):
        inspect_dimensions(ezdxf.readfile(SHOP), drawing_digest(SHOP), mapping=choice)


def test_coincident_source_substitution_needs_review():
    doc = ezdxf.readfile(SHOP)
    doc.entitydb["48"].xtags.get_subclass("AcDbDimAssoc").update(DXFTag(331, "32"))
    trace = rows(inspect_dimensions(doc, "test", edited=["31"]))["33"]
    assert trace.relation == "broken"
    assert "Source is missing its association reactor" in trace.review
    assert trace.changed_sources == ["31"]


def test_disputed_native_link_visible_alongside_mapping():
    doc = ezdxf.readfile(SHOP)
    doc.entitydb["48"].xtags.get_subclass("AcDbDimAssoc").update(DXFTag(70, 1))
    choice = mapping()
    choice.choices[0].dimension = "33"
    for p in choice.choices[0].points:
        p.handle = "32"
    mapped = rows(inspect_dimensions(doc, drawing_digest(SHOP), deleted=["31"], mapping=choice))[
        "33"
    ]
    assert mapped.sources == ["31", "32"] and mapped.impact == "deleted"
    assert mapped.reviewer == choice.choices[0]
