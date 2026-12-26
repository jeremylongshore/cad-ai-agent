"""Unopened project review packets, replay and synthetic second-reader controls."""

import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.cli.engineering_packet import replay_packet
from cad_dxf_agent.cli.packet import publish_packet
from cad_dxf_agent.core.dxf_measure import MeasureRequest, measure_dxf
from cad_dxf_agent.core.hand_check import blank_check, reconcile
from cad_dxf_agent.models.hand_check import HandCheck

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures"
FLOOR = FIXTURES / "revision/egress"
CALCS = FIXTURES / "revision/engineering"
PDF = FIXTURES / "pdf_review"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sender(
    packet, source=FLOOR / "floor-ft.dxf", picks=FLOOR / "route.json", rules=FLOOR / "limits.json"
):
    return main(
        [
            "measure-dxf",
            str(source),
            "--selection",
            str(picks),
            "--rules",
            str(rules),
            "--packet",
            str(packet),
        ]
    )


@pytest.fixture(scope="module")
def packet(tmp_path_factory):
    path = tmp_path_factory.mktemp("sender") / "floor.zip"
    assert sender(path) == 0
    return path


def review(path):
    return ["review-engineering", str(path), "--sha256", digest(path)]


def test_unopened_replay_and_hand_return(tmp_path, packet, capsys):
    with ZipFile(packet) as archive:
        inventory = json.loads(archive.read("manifest.json"))
        assert inventory["kind"] == "engineering"
        overlay = archive.read("overlay.html").decode()
        assert 'class="trace"' in overlay and "Opening 36 · door" in overlay
        assert "Leg 4" in overlay and "32.0 ft" in overlay
        assert str(packet.parent) not in overlay
        assert archive.read("source.dxf") == (FLOOR / "floor-ft.dxf").read_bytes()
        assert (
            "findings.json"
            in next(a for a in inventory["artifacts"] if a["role"] == "overlay")["sources"]
        )
    form = tmp_path / "blank.json"
    check = tmp_path / "hand.json"
    result = tmp_path / "return.json"
    original = digest(packet)
    assert main([*review(packet), "--template", str(form)]) == 0
    assert capsys.readouterr().out == ""
    data = json.loads(form.read_bytes())
    assert data["value"] is None and data["expected"][0]["status"] == ""
    assert data["packet_sha256"] == original
    data.update(reviewer="Synthetic B", value=32, calculation="10 + 5 + 12 + 5 ft")
    data["expected"][0]["status"] = "pass"
    check.write_text(json.dumps(data))
    args = [*review(packet), "--hand-check", str(check)]
    assert main([*args, "--output", str(result)]) == 0
    saved = result.read_bytes()
    returned = json.loads(saved)
    assert returned["hand_check"] == data
    assert returned["issued"]["measurement"]["value"] == 32
    assert returned["comparisons"][0]["status"] == "agrees"
    assert main([*args, "--verify", str(result)]) == 0
    assert main([*args, "--output", str(result)]) == 2
    assert result.read_bytes() == saved
    returned["comparisons"][0]["status"] = "disagrees"
    result.write_text(json.dumps(returned))
    assert main([*args, "--verify", str(result)]) == 2
    assert digest(packet) == original


@pytest.mark.parametrize(
    "change", ["reviewer", "plate", "unit", "version", "missing", "duplicate", "blank"]
)
def test_ineligible_hand_checks_do_not_create_output(tmp_path, packet, change):
    issued = replay_packet(packet, digest(packet))
    form = blank_check(digest(packet), issued)
    form.update(reviewer="Synthetic B", value=32, calculation="10+5+12+5")
    form["expected"][0]["status"] = "pass"
    if change == "reviewer":
        form["reviewer"] = "  EXAMPLE   Reviewer "
    elif change == "plate":
        form["packet_sha256"] = "0" * 64
    elif change == "unit":
        form["unit"] = "m"
    elif change == "version":
        form["expected"][0]["version"] = "stale"
    elif change == "missing":
        form["expected"] = []
    elif change == "duplicate":
        form["expected"] *= 2
    else:
        form["calculation"] = " "
    hand = tmp_path / "review.json"
    hand.write_text(json.dumps(form))
    out = tmp_path / "out.json"
    assert main([*review(packet), "--hand-check", str(hand), "--output", str(out)]) == 2
    assert not out.exists()


@pytest.mark.parametrize(
    "value,stated,status",
    [
        (31.9, "pass", "agrees"),
        (31.89, "pass", "disagrees"),
        (32.01, "pass", "disagrees"),
        (32, "fail", "disagrees"),
        (None, "pass", "unresolved"),
    ],
)
def test_tolerance_check_also_reproduces_the_decision(tmp_path, value, stated, status):
    rules = json.loads((FLOOR / "limits.json").read_bytes())
    rules["rules"][0].update(threshold=31.9, tolerance=0.1)
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(rules))
    packet = tmp_path / "test.zip"
    assert sender(packet, rules=path) == 0
    issued = replay_packet(packet, digest(packet))
    form = blank_check(digest(packet), issued)
    form.update(reviewer="Synthetic B", calculation="Boundary control", value=value)
    form["expected"][0]["status"] = stated
    result = reconcile(digest(packet), issued, HandCheck.model_validate(form))
    assert result.comparisons[0].status == status
    assert result.issued.findings[0].status == "pass"


@pytest.mark.parametrize(
    "target", ["overlay.html", "findings.json", "source.dxf", "README.txt", "rules.json"]
)
def test_new_manifest_does_not_excuse_failed_recalculation(tmp_path, packet, target):
    with ZipFile(packet) as archive:
        members = {
            name: archive.read(name) for name in archive.namelist() if name != "manifest.json"
        }
    if target == "source.dxf":
        members[target] = (FLOOR / "floor-mm.dxf").read_bytes()
    else:
        members[target] += b" "
    changed = tmp_path / "changed.zip"
    publish_packet(changed, members, manifest="engineering")
    with pytest.raises(ValueError, match="differs on replay"):
        replay_packet(changed, digest(changed))


def test_packet_pin_and_ambiguous_members(tmp_path, packet):
    original = packet.read_bytes()
    with pytest.raises(ValueError, match="SHA-256"):
        replay_packet(packet, "0" * 64)
    assert sender(packet) == 2
    assert original == packet.read_bytes()
    dup = tmp_path / "dup.zip"
    dup.write_bytes(original)
    with ZipFile(dup, "a") as archive, pytest.warns(UserWarning, match="Duplicate"):
        archive.writestr("selection.json", b"{}")
    with pytest.raises(ValueError, match="Duplicate"):
        replay_packet(dup, digest(dup))
    empty = tmp_path / "empty.zip"
    with ZipFile(empty, "w"):
        pass
    with pytest.raises(ValueError, match="manifest"):
        replay_packet(empty, digest(empty))


@pytest.mark.parametrize("case", ["blocked", "missing", "regulatory"])
def test_unresolved_evidence_is_visible_and_does_not_agree(tmp_path, case):
    picks = json.loads((FLOOR / "route.json").read_bytes())
    rules = json.loads((FLOOR / "limits.json").read_bytes())
    if case == "blocked":
        picks["measure"]["openings"][0]["state"] = "blocked"
    elif case == "missing":
        del picks["level"]
    else:
        rules["rules"][0]["basis"] = "regulatory"
    name = "<script>alert(1)</script>"
    rules["rules"][0]["project_spec"] = name
    plan = tmp_path / "picks.json"
    spec = tmp_path / "limits.json"
    plan.write_text(json.dumps(picks))
    spec.write_text(json.dumps(rules))
    packet = tmp_path / "issue.zip"
    assert sender(packet, picks=plan, rules=spec) == 0
    issued = replay_packet(packet, digest(packet))
    assert issued.findings[0].status == "needs_review"
    with ZipFile(packet) as archive:
        html = archive.read("overlay.html").decode()
        assert name not in html and "&lt;script&gt;" in html
        if case != "regulatory":
            assert "Quantity withheld" in html
    form = blank_check(digest(packet), issued)
    form.update(reviewer="Synthetic B", calculation="Cannot confirm the route")
    form["expected"][0]["status"] = "needs_review"
    assert (
        reconcile(digest(packet), issued, HandCheck.model_validate(form)).comparisons[0].status
        == "unresolved"
    )


@pytest.mark.parametrize(
    "case,value", [("span", 4), ("route", 19), ("projected", 15), ("ratio", 0.25)]
)
def test_native_operations_replay(tmp_path, case, value):
    source = CALCS / "feet.dxf"
    selection = CALCS / f"{case}.json"
    if case == "projected":
        data = json.loads((CALCS / "route.json").read_bytes())
        data["measure"]["kind"] = "route_projected"
        selection = tmp_path / "projected.json"
        selection.write_text(json.dumps(data))
    measured = measure_dxf(MeasureRequest(source=source, selection=selection)).result
    rules = json.loads((FLOOR / "limits.json").read_bytes())
    rules["measurement_sha256"] = measured.artifacts[0].sha256
    rules["rules"][0].update(operation=measured.operation, unit=measured.unit, threshold=value)
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(rules))
    packet = tmp_path / "check.zip"
    assert sender(packet, source, selection, path) == 0
    issued = replay_packet(packet, digest(packet))
    assert issued.measurement.value == value and issued.findings[0].status == "pass"


def test_pdf_slab_and_openings(tmp_path):
    pytest.importorskip("pypdfium2")
    pytest.importorskip("PIL")
    source = ROOT / "src/cad_dxf_agent/examples/slab/slab.pdf"
    packet = tmp_path / "slab.zip"
    assert (
        main(
            [
                "review-pdf-measurement",
                str(PDF / "issued-area.json"),
                "--source",
                str(source),
                "--calibration",
                str(PDF / "issued-calibration.json"),
                "--rules",
                str(PDF / "project-rules.json"),
                "--packet",
                str(packet),
            ]
        )
        == 0
    )
    issued = replay_packet(packet, digest(packet))
    assert issued.measurement.value == 40 * 30 - 6 * 10 - 4 * 5
    assert issued.findings[0].status == "pass"
    with ZipFile(packet) as archive:
        html = archive.read("overlay.html")
        assert html.count(b'class="deduction"') == 2
        assert b"data:image/png;base64," in html and b"Page 1" in html
