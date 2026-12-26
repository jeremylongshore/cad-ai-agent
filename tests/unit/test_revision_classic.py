"""Comparison, overlay and native revision of classic planar POLYLINE records."""

import ezdxf
import pytest

from cad_dxf_agent.core.comparison.applier import RevisionApplier
from cad_dxf_agent.core.comparison.engine import ComparisonEngine
from cad_dxf_agent.core.comparison.revision_ops import comparison_result_to_ops
from cad_dxf_agent.models.comparison_schema import (
    ApprovalDecision,
    ApprovalSet,
    ApprovalStatus,
    RevisionOp,
)


def apply(doc, result):
    ops = [
        RevisionOp.model_validate_json(o.model_dump_json())
        for o in comparison_result_to_ops(result)
    ]
    approvals = ApprovalSet(
        decisions=[ApprovalDecision(op_id=o.op_id, status=ApprovalStatus.APPROVED) for o in ops]
    )
    return RevisionApplier(doc).apply(ops, approvals).applied


def outline(doc, factor=1):
    return doc.modelspace().add_polyline2d(
        [
            (0, 0, factor, 2 * factor, 0.25),
            (10 * factor, 0, 0, 0, 0),
            (10 * factor, 8 * factor, 0, 0, -0.5),
        ],
        format="xyseb",
        close=True,
        dxfattribs={
            "extrusion": (0, 0, -1),
            "elevation": (0, 0, 3 * factor),
            "default_start_width": 0.5 * factor,
            "default_end_width": 0.75 * factor,
        },
    )


def native(path):
    return (
        path.is_closed,
        path.dxf.extrusion,
        path.dxf.elevation,
        path.dxf.default_start_width,
        path.dxf.default_end_width,
        list(path.points_in_wcs()),
        [(v.dxf.start_width, v.dxf.end_width, v.dxf.bulge) for v in path.vertices],
    )


@pytest.mark.parametrize("change", ["curve", "width", "closure", "shape", "addition"])
def test_mirrored_elevated_revisions_roundtrip_through_overlay_and_delivery(tmp_path, change):
    a, b, c = [tmp_path / f"{name}.dxf" for name in ("issued", "revised", "delivered")]
    doc = ezdxf.new()
    if change == "addition":
        doc.saveas(a)
    poly = outline(doc)
    assert list(poly.points_in_wcs())[2] == (-10, 8, -3)
    before = native(poly)
    if change != "addition":
        doc.saveas(a)
    if change == "curve":
        poly.vertices[0].dxf.bulge = -0.75
    if change == "width":
        poly.dxf.default_end_width = 0.875
    if change == "closure":
        poly.close(False)
    if change == "shape":
        poly.vertices[1].dxf.location = (12, 0, 0)
        poly.vertices[1].dxf.start_width = 2.5
        poly.vertices[2].dxf.bulge = 0.75
        poly.dxf.default_start_width = 0.625
    doc.saveas(b)
    engine = ComparisonEngine()
    diff = engine.compare(a, b)
    assert diff.total_changes == 1
    engine.generate_outputs(a, b, diff, tmp_path / "review")
    overlay = ezdxf.readfile(tmp_path / "review/diff_overlay.dxf")
    layer = "AI_ADDED" if change == "addition" else "AI_MODIFIED"
    paths = list(overlay.modelspace().query(f'POLYLINE[layer=="{layer}"]'))
    expected = [native(poly)] if change == "addition" else [before, native(poly)]
    assert [native(p) for p in paths] == expected
    working = ezdxf.readfile(a)
    (op,) = apply(working, diff)
    assert op.success, op.error
    working.saveas(c)
    delivered = ezdxf.readfile(c).modelspace().query("POLYLINE").first
    assert native(delivered) == native(poly)
    if change != "addition":
        assert [v.dxf.handle for v in delivered.vertices] == [v.dxf.handle for v in poly.vertices]
    assert engine.compare(b, c).total_changes == 0


def test_classic_widths_scale_but_bulges_do_not(tmp_path):
    a, b = tmp_path / "ft.dxf", tmp_path / "in.dxf"
    for filename, unit, factor in [(a, ezdxf.units.FT, 1), (b, ezdxf.units.IN, 12)]:
        doc = ezdxf.new()
        doc.units = unit
        outline(doc, factor)
        doc.saveas(filename)
    assert ComparisonEngine().compare(a, b).total_changes == 0


@pytest.mark.parametrize("flags", [2, 4, 8])
def test_revision_cannot_reinterpret_a_fitted_or_3d_chain(tmp_path, flags):
    a, b = tmp_path / "a.dxf", tmp_path / "b.dxf"
    doc = ezdxf.new()
    poly = doc.modelspace().add_polyline2d([(0, 0), (10, 0), (10, 8)])
    doc.saveas(a)
    poly.dxf.flags |= flags
    doc.saveas(b)
    for source, revision in [(a, b), (b, a)]:
        diff = ComparisonEngine().compare(source, revision)
        working = ezdxf.readfile(source)
        path = working.entitydb[poly.dxf.handle]
        before = native(path)
        (op,) = apply(working, diff)
        assert not op.success
        assert native(path) == before
