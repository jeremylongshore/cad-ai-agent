"""Round trips from original IFC solid checks to an attributed, replayable review."""

import json
from pathlib import Path

import pytest

from cad_dxf_agent.bim import inventory_worker
from cad_dxf_agent.bim.bcf import verify_bcf
from cad_dxf_agent.bim.federation import IDENTITY, federate
from cad_dxf_agent.bim.review import Decision, Review, replay
from cad_dxf_agent.bim.solids import check_solids
from cad_dxf_agent.cli.analyze import main

SAMPLES = Path(inventory_worker.__file__).parent / "examples"
BEAM, DUCT = SAMPLES / "beam.ifc", SAMPLES / "duct.ifc"


@pytest.fixture(scope="module")
def report():
    pytest.importorskip("ifcopenshell")
    pytest.importorskip("OCP")
    frame = federate(BEAM, DUCT, transform=IDENTITY)
    return check_solids(BEAM, DUCT, transform=IDENTITY, confirmation=frame.alignment_id)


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
    assert main([*args, str(second), "--output", str(first)]) == 2
    assert first.read_bytes() == original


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
