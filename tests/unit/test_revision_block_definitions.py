import ezdxf
import pytest
from ezdxf import units

from cad_dxf_agent.cli.main import main
from cad_dxf_agent.core.comparison.applier import RevisionApplier
from cad_dxf_agent.core.comparison.diff_overlay import write_diff_overlay
from cad_dxf_agent.core.comparison.engine import ComparisonEngine
from cad_dxf_agent.core.comparison.revision_ops import comparison_result_to_ops
from cad_dxf_agent.models.comparison_schema import (
    ApprovalDecision,
    ApprovalSet,
    ApprovalStatus,
    RevisionOp,
)


def nested_line(reference):
    (child,) = reference.virtual_entities()
    (line,) = child.virtual_entities()
    return line


def test_nested_revision_geometry_survives_review_overlay_and_offline_replay(tmp_path):
    master, revision, overlay, delivery = (
        tmp_path / f"{name}.dxf" for name in ("master", "revision", "overlay", "delivery")
    )
    doc = ezdxf.new()
    line = doc.blocks.new("GLYPH").add_line((0, 0), (2, 0))
    doc.blocks.new("DEVICE").add_blockref("GLYPH", (1, 0))
    doc.modelspace().add_blockref("DEVICE", (20, 0))
    doc.saveas(master)
    line.dxf.end = (0, 5)
    for x in (40, 60):
        doc.modelspace().add_blockref("DEVICE", (x, 0))
    doc.saveas(revision)
    comparison = ComparisonEngine().compare(master, revision)
    ops = [
        RevisionOp.model_validate_json(op.model_dump_json())
        for op in comparison_result_to_ops(comparison)
    ]
    assert len(ops) == 3
    additions = [op for op in ops if op.op_type.value == "add"]
    assert len(additions) == 2
    assert all("separate revision definition" in op.description for op in additions)
    write_diff_overlay(master, comparison, overlay, revision_path=revision)
    highlights = ezdxf.readfile(overlay).modelspace().query('INSERT[layer=="AI_ADDED"]')
    assert sorted(tuple(nested_line(ref).dxf.end) for ref in highlights) == [(41, 5, 0), (61, 5, 0)]

    revision.unlink()
    target = ezdxf.readfile(master)
    names = set(target.blocks.block_names())
    RevisionApplier(target).apply(ops, ApprovalSet(decisions=[]))
    assert set(target.blocks.block_names()) == names
    assert len(target.modelspace().query("INSERT")) == 1
    approvals = ApprovalSet(
        decisions=[
            ApprovalDecision(op_id=op.op_id, status=ApprovalStatus.APPROVED) for op in additions
        ]
    )
    applied = RevisionApplier(target).apply(ops, approvals)
    assert [item.success for item in applied.applied] == [True, True]
    target.saveas(delivery)
    original, first, second = sorted(
        ezdxf.readfile(delivery).modelspace().query("INSERT"), key=lambda ref: ref.dxf.insert.x
    )
    assert original.dxf.name == "DEVICE"
    assert first.dxf.name == second.dxf.name != original.dxf.name
    assert nested_line(original).dxf.end == (23, 0, 0)
    for ref in (first, second):
        x = ref.dxf.insert.x + 1
        actual = nested_line(ref)
        assert (actual.dxf.start, actual.dxf.end) == ((x, 0, 0), (x, 5, 0))


@pytest.mark.parametrize("name", ["DEVICE", "*U25"])
def test_cli_imports_new_revision_family_in_master_units(tmp_path, name):
    master, revision, delivery = (tmp_path / f"{s}.dxf" for s in ("master", "revision", "out"))
    doc = ezdxf.new()
    doc.units = units.FT
    doc.saveas(master)
    doc.units = units.IN
    doc.blocks.new(name).add_line((0, 0), (12, 0))
    doc.modelspace().add_blockref(name, (48, 0))
    doc.saveas(revision)
    assert (
        main(["apply", str(master), str(revision), "--approve-all", "--output", str(delivery)]) == 1
    )
    assert ComparisonEngine().compare(delivery, revision).total_changes == 0
    (ref,) = ezdxf.readfile(delivery).modelspace().query("INSERT")
    (line,) = ref.virtual_entities()
    assert tuple(line.dxf.start) == pytest.approx((4, 0, 0))
    assert tuple(line.dxf.end) == pytest.approx((5, 0, 0))


def test_equivalent_reachable_family_reuses_master_name(tmp_path):
    master, revision, delivery = (tmp_path / f"{s}.dxf" for s in ("master", "revision", "out"))
    for path in (master, revision):
        doc = ezdxf.new()
        if path == revision:
            doc.blocks.new("UNREFERENCED").add_circle((0, 0), 5)
        doc.blocks.new("GLYPH").add_line((0, 0), (2, 0))
        doc.blocks.new("DEVICE").add_blockref("GLYPH", (1, 0))
        if path == revision:
            doc.modelspace().add_blockref("DEVICE", (5, 0))
        doc.saveas(path)
    (op,) = comparison_result_to_ops(ComparisonEngine().compare(master, revision))
    assert "revision definition" not in op.description
    assert (
        main(["apply", str(master), str(revision), "--approve-all", "--output", str(delivery)]) == 1
    )
    (ref,) = ezdxf.readfile(delivery).modelspace().query("INSERT")
    assert ref.dxf.name == "DEVICE"


@pytest.mark.parametrize(
    ("source_problem", "message"),
    [
        ("dangling", "Block definition not found"),
        ("cycle", "Recursive block definition"),
        ("newer", "master saved in the revision DXF version or newer"),
    ],
)
def test_unsupported_family_returns_reviewable_failure_without_editing_master(
    tmp_path, source_problem, message
):
    master, revision = (tmp_path / f"{s}.dxf" for s in ("master", "revision"))
    ezdxf.new("R2013").saveas(master)
    source = ezdxf.new("R2018" if source_problem == "newer" else "R2013")
    family = source.blocks.new("DEVICE")
    if source_problem == "newer":
        family.add_line((0, 0), (1, 2))
    else:
        family.add_blockref("DEVICE" if source_problem == "cycle" else "MISSING", (1, 0))
    source.modelspace().add_blockref("DEVICE", (5, 0))
    source.saveas(revision)
    (op,) = comparison_result_to_ops(ComparisonEngine().compare(master, revision))
    assert message in op.description
    target = ezdxf.readfile(master)
    approvals = ApprovalSet(
        decisions=[ApprovalDecision(op_id=op.op_id, status=ApprovalStatus.APPROVED)]
    )
    (outcome,) = RevisionApplier(target).apply([op], approvals).applied
    assert not outcome.success and message in outcome.error
    assert "DEVICE" not in target.blocks and len(target.modelspace()) == 0


def test_existing_instances_can_independently_accept_and_undo_nested_definition(tmp_path):
    master, revision, overlay, delivery = (
        tmp_path / f"{name}.dxf" for name in ("master", "revision", "overlay", "delivery")
    )
    doc = ezdxf.new()
    glyph = doc.blocks.new("GLYPH").add_line((0, 0), (2, 0))
    doc.blocks.new("DEVICE").add_blockref("GLYPH", (1, 0))
    handles = []
    for x in (20, 40, 60):
        ref = doc.modelspace().add_blockref("DEVICE", (x, 0))
        ref.add_attrib("ID", str(x), (x, 2))
        handles.append(ref.dxf.handle)
    doc.saveas(master)
    glyph.dxf.end = (0, 5)
    doc.saveas(revision)
    result = ComparisonEngine().compare(master, revision)
    assert result.total_changes == result.summary["modified"] == 3
    write_diff_overlay(master, result, overlay, revision_path=revision)
    overlay_refs = ezdxf.readfile(overlay).modelspace().query('INSERT[layer=="AI_MODIFIED"]')
    assert sorted(tuple(nested_line(ref).dxf.end) for ref in overlay_refs) == [
        (21, 5, 0),
        (23, 0, 0),
        (41, 5, 0),
        (43, 0, 0),
        (61, 5, 0),
        (63, 0, 0),
    ]
    ops = [
        RevisionOp.model_validate_json(o.model_dump_json())
        for o in comparison_result_to_ops(result)
    ]
    assert {op.target_handle for op in ops} == set(handles)
    assert all("revision definition of DEVICE" in op.description for op in ops)
    revision.unlink()
    approvals = ApprovalSet(
        decisions=[
            ApprovalDecision(
                op_id=o.op_id,
                status=ApprovalStatus.REJECTED
                if o.target_handle == handles[1]
                else ApprovalStatus.APPROVED,
            )
            for o in ops
        ]
    )
    target = ezdxf.readfile(master)
    applied = RevisionApplier(target).apply(ops, approvals)
    assert {a.entity_handle for a in applied.applied if a.success} == {handles[0], handles[2]}
    target.saveas(delivery)
    restored = ezdxf.readfile(delivery)
    first, middle, last = [restored.entitydb[h] for h in handles]
    assert middle.dxf.name == "DEVICE"
    assert first.dxf.name == last.dxf.name != middle.dxf.name
    assert [tuple(nested_line(ref).dxf.end) for ref in (first, middle, last)] == [
        (21, 5, 0),
        (43, 0, 0),
        (61, 5, 0),
    ]
    assert [ref.get_attrib_text("ID") for ref in (first, middle, last)] == ["20", "40", "60"]
    reverse = [o.model_copy(update={"forward": o.reverse}) for o in ops]
    undo = RevisionApplier(restored).apply(reverse, approvals)
    assert len(undo.applied) == 2 and all(a.success for a in undo.applied)
    restored.saveas(delivery)
    reopened = ezdxf.readfile(delivery)
    assert [tuple(nested_line(reopened.entitydb[h]).dxf.end) for h in handles] == [
        (23, 0, 0),
        (43, 0, 0),
        (63, 0, 0),
    ]


@pytest.mark.parametrize("changed", [False, True])
def test_compare_existing_block_geometry_in_physical_units(tmp_path, changed):
    master, revision, delivery = (tmp_path / f"{s}.dxf" for s in ("master", "revision", "delivery"))
    for filename, factor, unit in [(master, 1, units.FT), (revision, 12, units.IN)]:
        doc = ezdxf.new()
        doc.units = unit
        end = (0, factor) if changed and filename == revision else (factor, 0)
        doc.blocks.new("GLYPH").add_line((0, 0), end)
        doc.blocks.new("DEVICE").add_blockref("GLYPH", (2 * factor, 0))
        doc.modelspace().add_blockref("DEVICE", (4 * factor, 0), dxfattribs={"xscale": -1})
        doc.saveas(filename)
    result = ComparisonEngine().compare(master, revision)
    assert result.total_changes == int(changed)
    if changed:
        assert (
            main(["apply", str(master), str(revision), "--approve-all", "--output", str(delivery)])
            == 1
        )
        (ref,) = ezdxf.readfile(delivery).modelspace().query("INSERT")
        assert ComparisonEngine().compare(delivery, revision).total_changes == 0
        line = nested_line(ref)
        assert tuple(line.dxf.start) == pytest.approx((2, 0, 0))
        assert tuple(line.dxf.end) == pytest.approx((2, 1, 0))


def test_reviewer_can_choose_a_definition_change_independently_of_a_move(tmp_path):
    master, revision = (tmp_path / f"{s}.dxf" for s in ("master", "revision"))
    doc = ezdxf.new()
    line = doc.blocks.new("DEVICE").add_line((0, 0), (2, 0))
    ref = doc.modelspace().add_blockref("DEVICE", (20, 0))
    doc.saveas(master)
    line.dxf.end = (0, 5)
    ref.translate(2, 0, 0)
    doc.saveas(revision)
    result = ComparisonEngine().compare(master, revision)
    assert result.summary["modified"] == 1 and result.total_changes == 1
    ops = comparison_result_to_ops(result)
    assert {op.op_type.value for op in ops} == {"move", "modify_attributes"}
    for selected, endpoint in [("move", (24, 0, 0)), ("modify_attributes", (20, 5, 0))]:
        approvals = ApprovalSet(
            decisions=[
                ApprovalDecision(op_id=op.op_id, status=ApprovalStatus.APPROVED)
                for op in ops
                if op.op_type.value == selected
            ]
        )
        target = ezdxf.readfile(master)
        (outcome,) = RevisionApplier(target).apply(ops, approvals).applied
        assert outcome.success
        (geometry,) = target.entitydb[ref.dxf.handle].virtual_entities()
        assert geometry.dxf.end == endpoint


def test_recompare_verified_alias_and_review_a_later_local_edit(tmp_path):
    master, revision, delivery = (tmp_path / f"{s}.dxf" for s in ("master", "revision", "delivery"))
    doc = ezdxf.new()
    doc.layers.add("SYMBOL", color=3)
    glyph = doc.blocks.new("GLYPH").add_line((0, 0), (2, 0), dxfattribs={"layer": "SYMBOL"})
    doc.blocks.new("DEVICE").add_blockref("GLYPH", (1, 0))
    ref = doc.modelspace().add_blockref("DEVICE", (20, 0))
    doc.saveas(master)
    glyph.dxf.end = (0, 5)
    doc.saveas(revision)
    assert (
        main(["apply", str(master), str(revision), "--approve-all", "--output", str(delivery)]) == 1
    )
    engine = ComparisonEngine()
    assert engine.compare(delivery, revision).total_changes == 0
    assert engine.compare(revision, delivery).total_changes == 0
    actual = ezdxf.readfile(delivery)
    root = actual.blocks.get(actual.entitydb[ref.dxf.handle].dxf.name)
    actual.blocks.get(root[0].dxf.name)[0].dxf.end = (0, 7)
    actual.saveas(delivery)
    (op,) = comparison_result_to_ops(engine.compare(delivery, revision))
    assert op.target_handle == ref.dxf.handle
    approval = ApprovalSet(
        decisions=[ApprovalDecision(op_id=op.op_id, status=ApprovalStatus.APPROVED)]
    )
    assert RevisionApplier(actual).apply([op], approval).applied[0].success
    actual.saveas(delivery)
    assert nested_line(ezdxf.readfile(delivery).entitydb[ref.dxf.handle]).dxf.end == (21, 5, 0)
    assert engine.compare(delivery, revision).total_changes == 0


def test_changed_existing_definition_reports_incompatible_dxf_version(tmp_path):
    master, revision = (tmp_path / f"{s}.dxf" for s in ("master", "revision"))
    for dest, version, length in ((master, "R2013", 2), (revision, "R2018", 5)):
        drawing = ezdxf.new(version)
        drawing.blocks.new("DEVICE").add_line((0, 0), (length, 0))
        drawing.modelspace().add_blockref("DEVICE", (20, 0))
        drawing.saveas(dest)
    (op,) = comparison_result_to_ops(ComparisonEngine().compare(master, revision))
    assert "master saved in the revision DXF version or newer" in op.description
    doc = ezdxf.readfile(master)
    approvals = ApprovalSet(
        decisions=[ApprovalDecision(op_id=op.op_id, status=ApprovalStatus.APPROVED)]
    )
    (result,) = RevisionApplier(doc).apply([op], approvals).applied
    assert not result.success and "revision DXF version" in result.error
    (ref,) = doc.modelspace().query("INSERT")
    (line,) = ref.virtual_entities()
    assert ref.dxf.name == "DEVICE" and line.dxf.end == (22, 0, 0)
