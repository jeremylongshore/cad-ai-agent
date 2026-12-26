"""Round trips from original IFC solid checks to an attributed, replayable review."""

import json
from pathlib import Path

import pytest

from cad_dxf_agent.bim import inventory_worker
from cad_dxf_agent.bim.bcf import bcf_members, verify_bcf
from cad_dxf_agent.bim.federation import IDENTITY, federate
from cad_dxf_agent.bim.review import Decision, Review, replay
from cad_dxf_agent.bim.solids import Policy, check_solids
from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.cli.packet import publish_packet

SAMPLES = Path(inventory_worker.__file__).parent / "examples"
BEAM, DUCT = SAMPLES / "beam.ifc", SAMPLES / "duct.ifc"


@pytest.fixture(scope="module")
def report():
    pytest.importorskip("ifcopenshell")
    pytest.importorskip("OCP")
    frame = federate(BEAM, DUCT, transform=IDENTITY)
    return check_solids(
        BEAM,
        DUCT,
        transform=IDENTITY,
        confirmation=frame.alignment_id,
        policy=Policy(
            clearance_m=0.025, touch_policy="allow", classes=("IfcBeam", "IfcDuctSegment")
        ),
    )


def test_ifc_review_shared_frame_cli_history_replay_and_bcf(tmp_path, report):
    source = tmp_path / "original.json"
    source.write_text(report.model_dump_json(), encoding="utf-8")
    args = ["ifc-review", str(BEAM), str(DUCT), "--resume"]
    pair = report.results[0].pair_id
    row = ["--pair", pair, "--reviewer", "MEP", "--note", "Check the duct route"]
    first, second = tmp_path / "first.json", tmp_path / "returned.json"
    assert main([*args, str(source), *row, "--decision", "follow_up", "--output", str(first)]) == 0
    original = first.read_bytes()
    assert main([*args, str(first), *row, "--decision", "accept", "--output", str(second)]) == 0
    review = Review.model_validate_json(second.read_bytes())
    assert review.report == report and review.report.violation_count == 1
    assert [entry.action for entry in review.history] == ["follow_up", "accept"]
    bcf = tmp_path / "issues.bcf"
    assert main([*args, str(second), "--output", str(bcf)]) == 0
    verify_bcf(bcf, report)
    checked = tmp_path / "verified.json"
    assert main([*args, str(second), "--verify-bcf", str(bcf), "--output", str(checked)]) == 0
    assert checked.read_bytes() == second.read_bytes()
    assert main([*args, str(second), "--output", str(first)]) == 2
    assert first.read_bytes() == original


def test_ifc_review_no_publication_on_bcf_mismatch(tmp_path, report, monkeypatch, capsys):
    # Hold the native result fixed to isolate the recipient's archive checks.
    monkeypatch.setattr("cad_dxf_agent.bim.review.check_solids", lambda *a, **kw: report)
    saved = tmp_path / "saved.json"
    saved.write_text(Review.create(report).model_dump_json(), encoding="utf-8")
    args = ["ifc-review", str(BEAM), str(DUCT), "--resume", str(saved), "--verify-bcf"]
    destination = tmp_path / "verified.json"
    wrong_policy = report.model_copy(update={"policy": Policy()})
    changed = bcf_members(report)
    view = next(name for name in changed if name.endswith(".bcfv"))
    changed[view] += b" "
    for name, payload in (("policy.bcf", bcf_members(wrong_policy)), ("view.bcfzip", changed)):
        issued = tmp_path / name
        publish_packet(issued, payload)
        original = issued.read_bytes()
        assert main([*args, str(issued), "--output", str(destination)]) == 2
        assert not destination.exists()
        assert issued.read_bytes() == original
        captured = capsys.readouterr()
        assert captured.out == "" and "BCF" in captured.err


def test_ifc_review_cannot_verify_and_export_bcf_together(tmp_path, capsys):
    target = tmp_path / "new.bcfzip"
    args = ["ifc-review", "a.ifc", "b.ifc", "--resume", "saved.json", "--verify-bcf", "in.bcf"]
    assert main([*args, "--output", str(target)]) == 2
    assert "BCF verification or BCF export" in capsys.readouterr().err
    assert not target.exists()


def test_ifc_review_recomputes_measurements_and_rejects_replaced_model(tmp_path, report):
    path = tmp_path / "saved.json"
    data = report.model_dump(mode="json")
    data["results"][0]["evidence"]["common_m3"] = 4.0
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="reproduce"):
        replay(BEAM, DUCT, path)
    path.write_text(Review.create(report).model_dump_json())
    with pytest.raises(ValueError, match="reproduce"):
        replay(BEAM, SAMPLES / "clear.ifc", path)


def test_ifc_review_rejects_forged_pair_changed_history_and_empty_comment(report):
    pair = report.results[0].pair_id
    row = Decision(pair_id=pair, action="follow_up", reviewer="HVAC", note="Shift route")
    with pytest.raises(ValueError, match="violation"):
        Review.create(report, (row.model_copy(update={"pair_id": "0" * 64}),))
    saved = Review.create(report, (row,)).model_dump_json()
    with pytest.raises(ValueError, match="checksum"):
        Review.model_validate_json(saved.replace("Shift route", "Do nothing"))
    with pytest.raises(ValueError):
        Decision(pair_id=pair, action="accept", reviewer="HVAC", note="   ")


def test_ifc_review_requires_all_decision_fields(tmp_path):
    destination = tmp_path / "missing.json"
    args = ["ifc-review", "a.ifc", "b.ifc", "--resume", "saved.json", "--decision", "accept"]
    assert main([*args, "--output", str(destination)]) == 2
    assert not destination.exists()
