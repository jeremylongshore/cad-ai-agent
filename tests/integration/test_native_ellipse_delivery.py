"""Reopen native elliptical curves after review and measure them in the issued frame."""

import hashlib
import json
import math

import ezdxf
import pytest
from ezdxf.math import Matrix44, Vec3, arc_angle_span_rad

from cad_dxf_agent.cli.main import main
from cad_dxf_agent.core.comparison.applier import RevisionApplier
from cad_dxf_agent.core.comparison.approval import approve_op, build_initial_approvals, reject_op
from cad_dxf_agent.core.comparison.diff_overlay import write_diff_overlay
from cad_dxf_agent.core.comparison.engine import ComparisonEngine
from cad_dxf_agent.core.comparison.revision_ops import comparison_result_to_ops
from cad_dxf_agent.models.comparison_schema import AlignmentConfig, ComparisonConfig


@pytest.mark.parametrize(
    ("interval", "ratio", "edit"),
    [
        ((5.5, 0.8), 0.4, False),
        ((5.5, 0.8), 0.4, True),
        ((0, math.tau), 1, False),
        ((1.5, 1.5), 0.5, False),
        ((3.0, 5.0), -0.5, False),
    ],
)
def test_registered_ellipse_delivery(tmp_path, interval, ratio, edit):
    issued, revised = tmp_path / "issued.dxf", tmp_path / "revision.dxf"
    doc = ezdxf.new(units=ezdxf.units.IN)
    model = doc.modelspace()
    model.add_line((0, 0), (10, 0))
    if edit:
        model.add_ellipse((3, 5, 1), (2, 0, 0), 0.6)
    doc.saveas(issued)
    if edit:
        model.delete_entity(model.query("ELLIPSE").first)
    # Generate the survey in its own native frame without using the app's conversion.
    transform = Matrix44.z_rotate(math.pi / 2) @ Matrix44.translate(2, 0, 0) @ Matrix44.scale(25.4)
    model.query("LINE").first.transform(transform)
    axis = Vec3(4, -2, 0)
    normal = Vec3(1, 2, -3).normalize()
    model.add_ellipse(
        transform.transform((4, 6, 2)),
        transform.transform_direction(axis),
        ratio,
        *interval,
        dxfattribs={"extrusion": transform.transform_direction(normal).normalize()},
    )
    doc.units = ezdxf.units.MM
    doc.saveas(revised)
    sources = [p.read_bytes() for p in (issued, revised)]
    (reference,) = ezdxf.readfile(revised).modelspace().query("ELLIPSE")
    inverse = transform.copy()
    inverse.inverse()
    args = [
        str(issued),
        str(revised),
        "--control-points",
        "0,0:50.8,0",
        "10,0:50.8,254",
        "--approve-all",
    ]
    drawing, bundle = tmp_path / "new.dxf", tmp_path / "bundle"
    assert main(["apply", *args, "--output", str(drawing)]) == 1
    assert main(["bundle", *args, "--output-dir", str(bundle)]) == 1
    receipt = json.loads((bundle / "run_metadata.json").read_text())
    delivered = bundle / receipt["output_drawing"]["filename"]
    assert hashlib.sha256(delivered.read_bytes()).hexdigest() == receipt["output_drawing"]["sha256"]
    assert receipt["failure_count"] == 0
    config = ComparisonConfig(
        alignment=AlignmentConfig(
            enabled=True,
            control_point_units="native",
            control_points=[((0, 0), (50.8, 0)), ((10, 0), (50.8, 254))],
        )
    )
    result = ComparisonEngine().compare(issued, revised, config)
    snapshot = tmp_path / "overlay.dxf"
    write_diff_overlay(issued, result, snapshot)
    for path in (drawing, delivered, bundle / "diff_overlay.dxf", snapshot):
        loaded = ezdxf.readfile(path)
        assert loaded.units == ezdxf.units.IN
        ellipses = loaded.modelspace().query("ELLIPSE")
        if path in (drawing, delivered):
            (line,) = loaded.modelspace().query("LINE")
            assert line.dxf.start == (0, 0, 0) and line.dxf.end == (10, 0, 0)
            (ellipse,) = ellipses
        else:
            (ellipse,) = [
                e
                for e in ellipses
                if e.dxf.layer == ("AI_MODIFIED" if edit else "AI_ADDED")
                and e.dxf.major_axis.isclose(axis)
            ]
        for actual, original in [
            (ellipse.dxf.center, reference.dxf.center),
            (ellipse.start_point, reference.start_point),
            (ellipse.end_point, reference.end_point),
        ]:
            assert tuple(actual) == pytest.approx(tuple(inverse.transform(original)))
        assert tuple(ellipse.dxf.major_axis) == pytest.approx(tuple(axis))
        assert tuple(ellipse.dxf.extrusion) == pytest.approx(tuple(normal))
        assert ellipse.dxf.ratio == pytest.approx(ratio)
        assert arc_angle_span_rad(ellipse.dxf.start_param, ellipse.dxf.end_param) == pytest.approx(
            arc_angle_span_rad(*interval)
        )
    assert [p.read_bytes() for p in (issued, revised)] == sources
    assert [hashlib.sha256(b).hexdigest() for b in sources] == [
        receipt["master_hash"],
        receipt["revision_hash"],
    ]


def test_concentric_reordered_equivalent_ellipses(tmp_path, capsys):
    paths = [tmp_path / "a.dxf", tmp_path / "b.dxf"]
    records = [
        ((2, 0, 0), 0.4, 5.5, 0.8),
        ((2, 0, 0), 0.4, 2, 3),
        ((4, 0, 0), 1, 0, math.tau),
        ((4, 0, 0), 1, 2.5, 4),
        ((2, 0, 0), 0.5, 0, 0),
    ]
    for i, path in enumerate(paths):
        doc = ezdxf.new()
        for axis, ratio, start, end in reversed(records) if i else records:
            if i:
                delta = math.pi if ratio != 1 else math.pi / 2
                axis = Vec3(axis).rotate(delta)
                start, end = start - delta, end - delta
            doc.modelspace().add_ellipse((3, 6, 1), axis, ratio, start, end)
        doc.saveas(path)
    assert main(["--json", "dry-run", *map(str, paths)]) == 0
    review = json.loads(capsys.readouterr().out)
    assert review["summary"]["unchanged"] == len(records)
    assert review["ops"] == []


@pytest.mark.parametrize("older", [True, False])
def test_undeliverable_ellipse_preserves_previous_output(tmp_path, capsys, older):
    master, revision, previous = [
        tmp_path / f"{name}.dxf" for name in ("master", "revision", "issued")
    ]
    doc = ezdxf.new("R12" if older else "R2010", units=0)
    doc.modelspace().add_line((0, 0), (10, 0))
    doc.saveas(master)
    doc = ezdxf.new(units=0)
    doc.modelspace().add_line((0, 0), (10, 0))
    axis = (3, 0, 0) if older else (3, 0, 1)
    doc.modelspace().add_ellipse((5, 5), axis, 0.5)
    doc.saveas(revision)
    previous.write_bytes(master.read_bytes())
    assert (
        main(["apply", str(master), str(revision), "--approve-all", "--output", str(previous)]) == 2
    )
    assert ("R2000" if older else "must lie in its plane") in capsys.readouterr().err
    assert previous.read_bytes() == master.read_bytes()


def test_small_ratio_edit_changes_minor_axis_by_drawing_units(tmp_path):
    paths = [tmp_path / "a.dxf", tmp_path / "b.dxf"]
    for path, ratio in zip(paths, (1e-7, 2e-7), strict=True):
        doc = ezdxf.new()
        doc.modelspace().add_ellipse((0, 0), (1e7, 0, 0), ratio)
        doc.saveas(path)
    out = tmp_path / "issued.dxf"
    assert main(["apply", *map(str, paths), "--approve-all", "--output", str(out)]) == 1
    (ellipse,) = ezdxf.readfile(out).modelspace().query("ELLIPSE")
    assert ellipse.minor_axis.magnitude == pytest.approx(2)


@pytest.mark.parametrize("accept_center", [True, False])
def test_review_center_and_shape_independently(tmp_path, accept_center):
    paths = [tmp_path / "before.dxf", tmp_path / "after.dxf"]
    for i, path in enumerate(paths):
        doc = ezdxf.new()
        doc.modelspace().add_ellipse((1 + i, 0, 0), (3 + i, 0, 0), 0.4 + i * 0.1)
        doc.saveas(path)
    geom, shape = comparison_result_to_ops(ComparisonEngine().compare(*paths))
    ops = [geom, shape]
    choices = build_initial_approvals(ops)
    approve_op(choices, (geom if accept_center else shape).op_id)
    reject_op(choices, (shape if accept_center else geom).op_id)
    master = ezdxf.readfile(paths[0])
    result = RevisionApplier(master).apply(ops, choices)
    assert result.success_count == result.rejected_count == 1
    out = tmp_path / "reviewed.dxf"
    master.saveas(out)
    (ellipse,) = ezdxf.readfile(out).modelspace().query("ELLIPSE")
    assert ellipse.dxf.center.x == (2 if accept_center else 1)
    assert ellipse.dxf.major_axis.x == (3 if accept_center else 4)
    assert ellipse.dxf.ratio == pytest.approx(0.4 if accept_center else 0.5)
    # A saved decision with a malformed shape must not be silently clamped by a DXF setter.
    invalid = shape.model_copy(update={"forward": {"major_axis": (9, 0, 0), "ratio": 0}})
    choices = build_initial_approvals([invalid])
    approve_op(choices, invalid.op_id)
    assert RevisionApplier(master).apply([invalid], choices).failure_count == 1
    assert master.modelspace().query("ELLIPSE").first.dxf.major_axis == ellipse.dxf.major_axis
