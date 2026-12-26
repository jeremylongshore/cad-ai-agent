"""Native face, path and net-area checks with independently calculated controls."""

import hashlib
import json
from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.dxf_measure import MeasureRequest, measure_dxf
from cad_dxf_agent.core.review import ReviewError

DATA = Path(__file__).parents[1] / "fixtures/revision/engineering"
FEET = DATA / "feet.dxf"
MM = DATA / "millimeters.dxf"


def pick(name):
    return json.loads((DATA / f"{name}.json").read_bytes())


def run(tmp_path, selection, source=FEET, **kwargs):
    path = tmp_path / "selection.json"
    path.write_text(json.dumps(selection))
    return measure_dxf(MeasureRequest(source=source, selection=path, **kwargs))


def change(tmp_path, update):
    doc = ezdxf.readfile(FEET)
    update(doc)
    path = tmp_path / "changed.dxf"
    doc.saveas(path)
    return path


def review(report, why):
    assert report.result.status == "review"
    assert why in report.result.reason
    assert report.result.coverage.evaluated == 0
    assert report.result.coverage.unresolved[0].reason == report.result.reason
    assert report.result.value is None and report.trace.calculation is None


def limits(tmp_path, result, maximum):
    rules = json.loads((DATA.parents[1] / "pdf_review/project-rules.json").read_bytes())
    rules["measurement_sha256"] = result.artifacts[0].sha256
    rules["rules"][0].update(
        operation=result.operation,
        unit=result.unit,
        rule_id="TEST-MAX",
        formula="maximum",
        threshold=maximum,
    )
    path = tmp_path / "limits.json"
    path.write_text(json.dumps(rules))
    return path


@pytest.mark.parametrize("source,scale", [(FEET, 1), (MM, 304.8)])
def test_face_span_overlap_and_native_witness(tmp_path, source, scale):
    report = run(tmp_path, pick("span"), source)
    witness = report.trace.calculation
    assert witness.start == pytest.approx((5 * scale, 0, 0))
    assert witness.end == pytest.approx((5 * scale, 4 * scale, 0))
    assert witness.overlap == 6
    assert report.result.value == 4
    assert report.result.unit == "ft"
    assert [s.handle for s in report.result.sources] == ["2F", "30", "31"]
    assert {s.source_sha256 for s in report.result.sources} == {
        hashlib.sha256(source.read_bytes()).hexdigest()
    }
    assert run(tmp_path, dict(pick("span"), unit="mm"), source).result.value == 1219.2


@pytest.mark.parametrize("source,name", [(FEET, "route"), (MM, "route-mm")])
def test_reversed_3d_links_slope_and_riser(tmp_path, source, name):
    selection = pick(name)
    report = run(tmp_path, selection, source)
    path = report.trace.calculation
    assert [leg.handle for leg in path.legs] == ["32", "33", "33"]
    assert [leg.spatial for leg in path.legs] == [5, 12, 2]
    assert [leg.projected for leg in path.legs] == [3, 12, 0]
    assert path.legs[0].end == path.legs[1].start
    assert report.result.value == 5 + 12 + 2 and path.projected == 3 + 12
    assert report.result.operation == "dxf.route_spatial"
    rules = limits(tmp_path, report.result, 19)
    selection["measure"]["kind"] = "route_projected"
    projected = run(tmp_path, selection, source)
    assert projected.result.value == 15
    assert projected.trace.calculation == path
    assert projected.result.operation == "dxf.route_projected"
    assert run(tmp_path, selection, source, rules=rules).result.findings[0].status == "needs_review"


@pytest.mark.parametrize("source", [FEET, MM])
def test_net_areas_and_inclusive_maximum_agree_across_units(tmp_path, source):
    selection = pick("ratio")
    report = run(tmp_path, selection, source)
    a = report.trace.calculation
    assert a.numerator.gross == 12 * 10 and a.numerator.deductions == (10, 10)
    assert a.denominator.gross == 20 * 21 and a.denominator.deductions == (20,)
    assert a.numerator.net == 100 and a.denominator.net == 400
    assert report.result.value == 100 / 400 and report.result.unit == "ratio"
    for limit, status in [(0.25, "pass"), (0.249999, "fail")]:
        rules = limits(tmp_path, report.result, limit)
        review_result = run(tmp_path, selection, source, rules=rules).result
        assert review_result.findings[0].status == status
    selection["unit"] = "m"
    converted = run(tmp_path, selection, source)
    assert converted.trace.calculation.numerator.net == pytest.approx(100 * 0.3048**2)
    assert converted.result.value == 0.25


@pytest.mark.parametrize(
    "selection,changes,why",
    [
        ("span", {"obstructions": None}, "Identify the obstructions"),
        ("span", {"obstructions": ["3D"]}, "missing from model"),
        ("span", {"faces": [{"handle": "2F"}, {"handle": "30"}]}, "Choose an edge"),
        ("span", {"faces": [{"handle": "2F"}, {"handle": "30", "edge": 7}]}, "Missing"),
        ("span", {"faces": [{"handle": "2F"}, {"handle": "30", "edge": 1}]}, "parallel"),
        ("route", {"links": ["32", "FFF"]}, "missing"),
        ("route", {"links": ["32", "2F"]}, "XYZ endpoint"),
        ("route", {"links": ["32", "32"]}, "repeats"),
        ("route", {"max_elevation": 4}, "level"),
        ("route", {"obstructions": None}, "Identify the obstructions"),
        ("ratio", {"denominator": {"outline": "2F", "voids": []}}, "closed"),
        ("ratio", {"numerator": {"outline": "38", "voids": ["39", "39"]}}, "Overlapping"),
        ("ratio", {"denominator": {"outline": "3B", "voids": ["39"]}}, "strictly inside"),
    ],
)
def test_incomplete_selections(tmp_path, selection, changes, why):
    selected = pick(selection)
    selected["measure"].update(changes)
    report = run(tmp_path, selected)
    review(report, why)
    # Even a reviewer binding the incomplete trace cannot turn it into a pass.
    rules = limits(tmp_path, report.result, 500)
    result = run(tmp_path, selected, rules=rules).result
    assert result.findings[0].status == "needs_review"


@pytest.mark.parametrize("key", ["level", "elevation"])
def test_unknown_floor(tmp_path, key):
    selection = pick("ratio")
    del selection[key]
    review(run(tmp_path, selection), "single level")


def test_unknown_units_and_stacked_geometry(tmp_path):
    source = change(tmp_path, lambda d: setattr(d, "units", 0))
    review(run(tmp_path, pick("span"), source), "INSUNITS")
    source = change(tmp_path, lambda d: d.entitydb["39"].translate(0, 0, 10))
    review(run(tmp_path, pick("ratio"), source), "elevation")
    source = change(tmp_path, lambda d: setattr(d.entitydb["32"].dxf, "start", (3, 10, 3)))
    review(run(tmp_path, pick("route"), source), "XYZ endpoint")


def test_degenerate_denominator_and_touching_void(tmp_path):
    def collapse(doc):
        doc.entitydb["3B"].set_points([(0, 0), (10, 0), (20, 0)])

    review(run(tmp_path, pick("ratio"), change(tmp_path, collapse)), "zero area")
    source = change(tmp_path, lambda d: d.entitydb["39"].translate(-1, 0, 0))
    review(run(tmp_path, pick("ratio"), source), "strictly inside")


def test_span_rejects_disjoint_faces_and_curves(tmp_path):
    source = change(tmp_path, lambda d: d.entitydb["30"].translate(8, 0, 0))
    review(run(tmp_path, pick("span"), source), "overlapping")

    def bend(doc):
        doc.entitydb["30"][0] = (8, 4, 0, 0, 0.5)

    review(run(tmp_path, pick("span"), change(tmp_path, bend)), "curved")


def test_obstruction_off_the_midpoint_and_on_route(tmp_path):
    source = change(tmp_path, lambda d: d.entitydb["31"].translate(5.5, -5, 0))
    report = run(tmp_path, pick("span"), source)
    review(report, "Obstruction 31")
    assert report.result.coverage.unresolved[0].source_index == 2
    source = change(tmp_path, lambda d: d.entitydb["31"].translate(0, 3.5, 0))
    review(run(tmp_path, pick("route"), source), "Obstruction 31")


def test_rotated_faces_with_tangent_circular_obstruction(tmp_path):
    selection = pick("span")

    def rotate(doc):
        doc.entitydb["2F"].dxf.end = (6, 8)
        doc.entitydb["30"].set_points([(2, 11), (-4, 3), (-5, 4)])
        circle = doc.modelspace().add_circle((3.8, 3.4), 1)
        selection["measure"]["obstructions"] = [circle.dxf.handle]

    source = change(tmp_path, rotate)
    review(run(tmp_path, selection, source), "Obstruction")
    selection["measure"]["obstructions"] = []
    report = run(tmp_path, selection, source)
    assert report.result.value == 5
    assert report.trace.calculation.start == (3, 4, 0)
    assert report.trace.calculation.end == (-1, 7, 0)


def test_cli_reopens_ratio_and_detects_modified_inputs(tmp_path, capsys):
    report = run(tmp_path, pick("ratio"))
    rules = limits(tmp_path, report.result, 0.25)
    args = [
        "measure-dxf",
        str(FEET),
        "--selection",
        str(DATA / "ratio.json"),
        "--rules",
        str(rules),
    ]
    saved = tmp_path / "result.json"
    assert main([*args, "--output", str(saved)]) == 0
    data = saved.read_bytes()
    assert json.loads(data) == json.loads(capsys.readouterr().out)
    assert main([*args, "--output", str(saved)]) == 2
    assert saved.read_bytes() == data
    verify = [*args, "--verify", str(saved)]
    assert main(verify) == 0
    altered = json.loads(data)
    altered["trace"]["calculation"]["numerator"]["net"] = 99
    saved.write_text(json.dumps(altered))
    assert main(verify) == 2
    saved.write_bytes(data)
    assert main([verify[0], str(MM), *verify[2:]]) == 2
    rules.write_bytes(rules.read_bytes() + b"\n")
    assert main(verify) == 2
    assert "differs" in capsys.readouterr().err


def test_selection_schema_rejects_unknown_or_duplicate_properties(tmp_path):
    selection = pick("route")
    with pytest.raises(ReviewError, match="schema_version"):
        run(tmp_path, dict(selection, schema_version=True))
    with pytest.raises(ReviewError, match="Extra inputs"):
        run(tmp_path, dict(selection, ignore_errors=True))
    path = tmp_path / "bad.json"
    path.write_bytes(b'{"level":"Other",' + (DATA / "route.json").read_bytes()[1:])
    with pytest.raises(ReviewError, match="duplicate"):
        measure_dxf(MeasureRequest(source=FEET, selection=path))


def test_published_ratio_rules_are_bound_to_one_source(tmp_path):
    rules = DATA / "ratio-rules.json"
    report = run(tmp_path, pick("ratio"), rules=rules)
    assert report.result.findings[0].status == "pass"
    equivalent = run(tmp_path, pick("ratio"), MM, rules=rules)
    assert equivalent.result.measurement.value == report.result.measurement.value
    assert equivalent.result.findings[0].status == "needs_review"
    assert report.trace.source_sha256 != equivalent.trace.source_sha256


def test_vertical_projection_and_point_obstruction(tmp_path):
    selection = pick("route")
    selection["measure"].update(links=["32"], kind="route_projected")

    def vertical(doc):
        doc.entitydb["32"].dxf.start = (0, 10, 6)

    source = change(tmp_path, vertical)
    result = run(tmp_path, selection, source)
    assert result.result.value == 0
    assert result.trace.calculation.spatial == 6

    def block(doc):
        vertical(doc)
        doc.entitydb["31"].translate(-1.5, 3.5, 0)

    review(run(tmp_path, selection, change(tmp_path, block)), "Obstruction")


def test_mirrored_plan_uses_world_coordinates(tmp_path):
    def mirror(doc):
        face = doc.entitydb["30"]
        face.dxf.extrusion = (0, 0, -1)
        face.set_points([(-8, 4), (-2, 4), (-2, 5), (-8, 5)])

    witness = run(tmp_path, pick("span"), change(tmp_path, mirror)).trace.calculation
    assert witness.start == (5, 0, 0)
    assert witness.end == (5, 4, 0)
