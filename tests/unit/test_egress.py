"""Hand calculations and negative controls for the selected single-floor route graph."""

import hashlib
import json
from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.dxf_measure import MeasureRequest, measure_dxf
from cad_dxf_agent.core.review import ReviewError

DATA = Path(__file__).parents[1] / "fixtures/revision/egress"
SOURCE = DATA / "floor-ft.dxf"
PICKS = DATA / "route.json"
LIMITS = DATA / "limits.json"


@pytest.fixture
def selection():
    return json.loads(PICKS.read_bytes())


def run(tmp_path, selection, doc=None, limits=None):
    path = tmp_path / "picks.json"
    path.write_text(json.dumps(selection))
    source = SOURCE
    if doc:
        source = tmp_path / "revised.dxf"
        doc.saveas(source)
    return measure_dxf(MeasureRequest(source=source, selection=path, rules=limits))


def changed():
    return ezdxf.readfile(SOURCE)


@pytest.mark.parametrize("unit,scale", [("ft", 1), ("mm", 304.8)])
def test_route_around_island_matches_hand_calculation(unit, scale):
    source = DATA / f"floor-{unit}.dxf"
    report = measure_dxf(MeasureRequest(source=source, selection=PICKS))
    path = report.trace.calculation
    assert path.status == "connected" and path.via == ("36", "37")
    assert [o.status for o in path.openings] == ["door", "exit"]
    assert path.openings[0].rooms == ("33", "34")
    assert path.openings[1].rooms == ("34",)
    assert [leg.handle for leg in path.legs] == ["33", "34", "34", "34"]
    # Offset corners are 4 ft across and 3 ft down from the openings.
    assert [leg.projected for leg in path.legs] == [10, 5, 12, 5]
    assert path.legs[1].end == pytest.approx((16 * scale, 3 * scale, 0))
    assert path.legs[2].end == pytest.approx((28 * scale, 3 * scale, 0))
    assert report.result.value == 10 + 5 + 12 + 5 == path.length
    assert report.result.scope.levels == ("Ground",)
    assert "midpoints" in report.result.policy.name and report.result.warnings
    assert {s.handle for s in report.result.sources} == {"33", "34", "35", "36", "37", "38"}
    assert report.trace.source_sha256 == hashlib.sha256(source.read_bytes()).hexdigest()


@pytest.mark.parametrize(
    "change,expected",
    [
        ("near", "inaccessible_opening"),
        ("partial", "inaccessible_opening"),
        ("internal_exit", "inaccessible_opening"),
        ("removed", "disconnected"),
        ("barrier", "disconnected"),
        ("locked", "blocked_door"),
        ("covered", "blocked_door"),
        ("stairs", "stairs"),
        ("unknown", "unknown_exit"),
        ("state", "unknown_exit"),
        ("no_exit", "unknown_exit"),
        ("origin", "blocked_origin"),
    ],
)
def test_no_shortcut_across_wall_or_unconfirmed_exit(tmp_path, selection, change, expected):
    doc = changed()
    measure = selection["measure"]
    door, exit_gate = measure["openings"]
    if change == "near":
        doc.entitydb["36"].translate(-0.001, 0, 0)
    elif change == "partial":
        doc.entitydb["36"].dxf.start = (12, -1, 0)
    elif change == "internal_exit":
        door["role"] = "exit"
    elif change == "removed":
        measure["openings"] = [exit_gate]
    elif change == "barrier":
        wall = doc.modelspace().add_line((22, 0), (22, 12))
        measure["obstructions"] = [wall.dxf.handle]
    elif change == "locked":
        door["state"] = "blocked"
    elif change == "covered":
        doc.entitydb["38"].translate(-5, 0, 0)
    elif change == "stairs":
        exit_gate["role"] = "stairs"
    elif change == "unknown":
        del exit_gate["role"]
    elif change == "state":
        del exit_gate["state"]
    elif change == "no_exit":
        measure["openings"] = [door]
    elif change == "origin":
        doc.entitydb["35"].dxf.location = (21, 6)
    report = run(tmp_path, selection, doc)
    path = report.trace.calculation
    assert path.status == expected
    assert path.length is None and not path.legs
    assert report.result.status == "review" and report.result.value is None
    assert report.result.coverage.unresolved[0].reason == report.result.reason
    if change == "covered":
        assert path.openings[0].blockers == ("38",)
    # A matching reviewed maximum cannot validate a missing route.
    rules = json.loads(LIMITS.read_bytes())
    rules["measurement_sha256"] = report.result.artifacts[0].sha256
    spec = tmp_path / "rules.json"
    spec.write_text(json.dumps(rules))
    replay = measure_dxf(
        MeasureRequest(
            source=tmp_path / "revised.dxf", selection=tmp_path / "picks.json", rules=spec
        )
    )
    assert replay.result.findings[0].status == "needs_review"
    assert "coverage" in replay.result.findings[0].reason


def test_shorter_known_exit_and_blocked_alternate(tmp_path, selection):
    doc = changed()
    alternate = doc.modelspace().add_line((1, 0), (3, 0))
    pick = dict(handle=alternate.dxf.handle, role="exit", state="open")
    selection["measure"]["openings"].append(pick)
    short = run(tmp_path, selection, doc)
    assert short.result.value == 6
    assert short.trace.calculation.via == (alternate.dxf.handle,)
    pick["state"] = "blocked"
    reroute = run(tmp_path, selection, doc)
    assert reroute.result.value == 32
    assert reroute.trace.calculation.via == ("36", "37")
    assert reroute.trace.calculation.openings[2].status == "blocked_door"


@pytest.mark.parametrize(
    "change,reason",
    [
        ("level", "level"),
        ("origin", "level"),
        ("upstairs", "elevation"),
        ("overlap", "overlaps"),
        ("missing", "missing"),
        ("boundary", "strictly"),
        ("duplicate", "touches"),
        ("units", "INSUNITS"),
        ("unclosed", "closed"),
        ("curve", "curved"),
    ],
)
def test_incomplete_geometry_never_produces_length(tmp_path, selection, change, reason):
    doc = changed()
    if change == "level":
        selection.pop("level")
    elif change == "origin":
        doc.entitydb["35"].translate(0, 0, 10)
    elif change == "upstairs":
        doc.entitydb["37"].translate(0, 0, 10)
    elif change == "overlap":
        doc.entitydb["34"].translate(-1, 0, 0)
    elif change == "missing":
        doc.modelspace().delete_entity(doc.entitydb["36"])
    elif change == "boundary":
        doc.entitydb["35"].dxf.location = (12, 6)
    elif change == "duplicate":
        doc.entitydb["37"].translate(-20, 0, 0)
    elif change == "units":
        doc.units = 0
    elif change == "unclosed":
        doc.entitydb["33"].closed = False
    elif change == "curve":
        doc.entitydb["38"][0] = (17, 4, 0, 0, 0.5)
    report = run(tmp_path, selection, doc)
    assert report.trace.calculation is None
    assert report.result.status == "review" and report.result.value is None
    assert reason in report.result.reason


def test_explicit_obstacles_and_unique_handles_required(tmp_path, selection):
    selection["measure"]["obstructions"] = ["36"]
    with pytest.raises(ReviewError, match="single role"):
        run(tmp_path, selection)
    del selection["measure"]["obstructions"]
    with pytest.raises(ReviewError, match="obstructions"):
        run(tmp_path, selection)
    selection["measure"]["obstructions"] = []
    assert run(tmp_path, selection).result.value == 30
    selection["measure"]["obstacle_margin"] = 0
    with pytest.raises(ReviewError, match="obstacle_margin"):
        run(tmp_path, selection)


def test_project_rule_and_tamper_replay(tmp_path, capsys):
    output = tmp_path / "route-review.json"
    args = ["measure-dxf", str(SOURCE), "--selection", str(PICKS), "--rules", str(LIMITS)]
    assert main([*args, "--output", str(output)]) == 0
    original = output.read_bytes()
    review = json.loads(original)
    assert review["result"]["findings"][0]["status"] == "pass"
    verify = [*args, "--verify", str(output)]
    assert main(verify) == 0
    review["trace"]["calculation"]["legs"][0]["end"][0] += 1
    output.write_text(json.dumps(review))
    assert main(verify) == 2
    output.write_bytes(original)
    assert main([args[0], str(DATA / "floor-mm.dxf"), *verify[2:]]) == 2
    limits = tmp_path / "updated.json"
    spec = json.loads(LIMITS.read_bytes())
    spec["rules"][0].update(version="2", threshold=31.99)
    limits.write_text(json.dumps(spec))
    assert main([*args[:-1], str(limits), "--verify", str(output)]) == 2
    capsys.readouterr()
    assert main([*args[:-1], str(limits)]) == 0
    assert json.loads(capsys.readouterr().out)["result"]["findings"][0]["status"] == "fail"
    assert output.read_bytes() == original


@pytest.mark.parametrize("unit", ["ft", "mm"])
def test_cli_nearby_door_remains_a_screen(unit, capsys):
    assert (
        main(["compliance", str(DATA / f"floor-{unit}.dxf"), "--profile", "ibc-2021", "--json"])
        == 2
    )
    report = json.loads(capsys.readouterr().out)
    assert not report["violation_count"] and report["pass_count"] > 0
    assert "Egress proximity screening" in report["review_reason"]
    [opening] = [f for f in report["findings"] if f["rule_id"] == "EGRESS-001"]
    assert opening["severity"] == "warning" and "3E" in opening["entity_handles"]


def test_stair_cannot_join_an_exit_across_the_wall(tmp_path, selection):
    selection["measure"]["openings"][0]["role"] = "stairs"
    report = run(tmp_path, selection)
    assert report.trace.calculation.status == "stairs"
    assert report.result.value is None


def test_enclosed_courtyard_cannot_become_an_exterior_exit(tmp_path, selection):
    doc = changed()
    m = doc.modelspace()
    # Surround a 4 x 4 courtyard with four non-overlapping room boundaries.
    doc.entitydb["33"].set_points([(0, 0), (12, 0), (12, 12), (0, 12)])
    doc.entitydb["34"].set_points([(16, 0), (20, 0), (20, 12), (16, 12)])
    lower = m.add_lwpolyline([(12, 0), (16, 0), (16, 4), (12, 4)], close=True)
    upper = m.add_lwpolyline([(12, 8), (16, 8), (16, 12), (12, 12)], close=True)
    spec = selection["measure"]
    spec.update(
        rooms=["33", "34", lower.dxf.handle, upper.dxf.handle],
        openings=[dict(handle="36", role="exit", state="open")],
        obstructions=[],
    )
    report = run(tmp_path, selection, doc)
    assert report.trace.calculation.status == "inaccessible_opening"
    assert report.result.value is None


def test_same_wall_ports_require_an_interior_turn(tmp_path, selection):
    doc = changed()
    # Cross from room 33 into 34, then back through the same wall into a third room.
    doc.entitydb["33"].set_points([(0, 0), (12, 0), (12, 6), (0, 6)])
    doc.entitydb["35"].dxf.location = (2, 3)
    doc.entitydb["36"].dxf.start = (12, 2)
    doc.entitydb["36"].dxf.end = (12, 4)
    doc.entitydb["37"].dxf.start = (0, 8)
    doc.entitydb["37"].dxf.end = (0, 10)
    room = doc.modelspace().add_lwpolyline([(0, 6), (12, 6), (12, 12), (0, 12)], close=True)
    second = doc.modelspace().add_line((12, 8), (12, 10))
    spec = selection["measure"]
    spec["rooms"].append(room.dxf.handle)
    spec["openings"].append(dict(handle=second.dxf.handle, role="door", state="open"))
    spec["obstructions"] = []
    report = run(tmp_path, selection, doc)
    path = report.trace.calculation
    assert path.via == ("36", second.dxf.handle, "37")
    assert [leg.handle for leg in path.legs] == ["33", "34", "34", room.dxf.handle]
    assert path.legs[1].end[0] > 12
    assert path.length > 10 + 6 + 12
