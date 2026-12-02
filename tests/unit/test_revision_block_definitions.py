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
    assert len(ops) == 2
    assert all("separate revision definition" in op.description for op in ops)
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
        decisions=[ApprovalDecision(op_id=op.op_id, status=ApprovalStatus.APPROVED) for op in ops]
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
