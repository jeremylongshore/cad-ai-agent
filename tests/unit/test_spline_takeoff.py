"""Regression cases for physical spline lengths and historical schedule replay."""

from __future__ import annotations

import math

import ezdxf
import numpy as np
import pytest
from ezdxf.math import BSpline

from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.core.spline_geometry import spline_length
from cad_dxf_agent.core.takeoff_comparison import compare_takeoff


def test_tilted_rational_rail_and_archive_replay(tmp_path):
    paths = [tmp_path / "issued.dxf", tmp_path / "addendum.dxf"]
    handles = []
    for path, unit, radius, scale in zip(paths, [2, 4], [10, 12], [1, 304.8], strict=True):
        doc = ezdxf.new(units=unit)
        r = radius * scale
        rail = doc.modelspace().add_rational_spline(
            [(r, 0, 0), (r, 0.6 * r, 0.8 * r), (0, 0.6 * r, 0.8 * r)],
            [1, math.sqrt(0.5), 1],
            degree=2,
            dxfattribs={"layer": "RAIL"},
        )
        handles.append(rail.dxf.handle)
        doc.layout().add_spline([(0, 0), (2, 3), (4, 5), (6, 0)])
        doc.saveas(path)

    result = compare_takeoff(*paths, unit="ft")
    [row] = result.rows
    assert result.version == 14 and (row.before, row.after, row.delta) == (15.71, 18.85, 3.14)
    assert row.before_items[0].entity_handles == handles[:1]
    assert row.after_items[0].entity_handles == handles[1:]
    assert (
        result.before.unmeasured_model_entities == {} and result.after.excluded_paper_entities == 1
    )
    historical = compare_takeoff(*paths, unit="ft", version=8)
    assert historical.rows[0].status == "review" and historical.rows[0].delta is None
    assert historical.after.unmeasured_model_entities == {"SPLINE": 1}


@pytest.mark.parametrize("periodic", [False, True])
def test_nonuniform_or_periodic_spans_match_independent_derivative_integral(tmp_path, periodic):
    points = [(0, 2, 4), (1, 7, 3), (4, -11, 2), (6, 0, 3), (7, 4, 1), (11, 0, 4)]
    knots = [0, 0, 0, 0, 0.25, 0.25, 1, 1, 1, 1]
    weights = [1, 0.6, 1.2, 0.7, 1, 2]
    if periodic:
        points += points[:3]
        weights += weights[:3]
        knots = list(range(len(points) + 4))
    doc = ezdxf.new()
    curve = doc.modelspace().add_rational_spline(points, weights, degree=3, knots=knots)
    if periodic:
        curve.dxf.flags |= 3
    path = tmp_path / "multi.dxf"
    doc.saveas(path)
    [entity] = load_dxf(path).entities
    reference = BSpline(points, 4, knots=knots, weights=weights)
    nodes, coeffs = np.polynomial.legendre.leggauss(80)
    expected = 0.0
    for a, b in zip(knots[3 : len(points)], knots[4 : len(points) + 1], strict=True):
        if b > a:
            for node, coeff in zip(nodes, coeffs, strict=True):
                t = (a + b) / 2 + node * (b - a) / 2
                expected += (b - a) / 2 * coeff * reference.derivative(t, 1)[1].magnitude
    measured = spline_length(entity, 0.0001)
    assert measured == pytest.approx(expected, rel=1e-7)


def test_unresolved_spline_does_not_drop_its_layer_or_poison_neighbor(tmp_path):
    from cad_dxf_agent.core.takeoff_engine import generate_takeoff

    doc = ezdxf.new(units=2)
    model = doc.modelspace()
    valid = model.add_open_spline([(0, 0), (5, 2), (10, 0)], degree=2)
    fit_only = model.add_spline([(0, 0), (4, 4), (7, 4), (10, 0)])
    model.add_line((0, 0), (0, 0, 9), dxfattribs={"layer": "RISER"})
    path = tmp_path / "review.dxf"
    doc.saveas(path)
    ctx = load_dxf(path)
    report = generate_takeoff(ctx, unit="ft")
    partial = next(
        i for i in report.items if i.category.value == "linear" and i.source_layer == "0"
    )
    assert partial.quantity is None and partial.measured_items[0].entity_handles == [
        valid.dxf.handle
    ]
    assert [p.handle for p in partial.unmeasured_paths] == [fit_only.dxf.handle]
    assert any(i.source_layer == "RISER" and i.quantity == 9 for i in report.items)
    ent = ctx.entities[0]
    for update in [
        {"spline_knots": []},
        {"spline_knots": [0, 0, 1, 0, 1, 1]},
        {"spline_weights": [1, 0, 1]},
        {"spline_weights": [1, float("nan"), 1]},
        {"spline_degree": 50},
        {"spline_flags": 1},
        {"spline_flags": 4},
    ]:
        changed = ent.model_copy(update={"attributes": {**ent.attributes, **update}})
        assert spline_length(changed, 0.0001) is None


def test_closed_backtracking_spline_has_length_even_with_zero_endpoint_chord(tmp_path):
    doc = ezdxf.new(units=2)
    curve = doc.modelspace().add_open_spline([(1, 2, z) for z in (0, 30, -30, 0)], degree=3)
    curve.closed = True
    path = tmp_path / "backtracking.dxf"
    doc.saveas(path)
    [entity] = load_dxf(path).entities
    assert spline_length(entity, 0.0001) == pytest.approx(60 / math.sqrt(3), rel=1e-7)
