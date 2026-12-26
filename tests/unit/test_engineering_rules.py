"""Offline project rules on the issued slab, including replay and abstention."""

import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.coordination import pdf_result
from cad_dxf_agent.core.engineering_rules import evaluate_rules
from cad_dxf_agent.models.coordination import CoordinationResult
from cad_dxf_agent.models.engineering_rules import RuleSet

ROOT = Path(__file__).resolve().parents[2]
PDF = ROOT / "src/cad_dxf_agent/examples/slab/slab.pdf"
DATA = ROOT / "tests/fixtures/pdf_review"
TRACE = DATA / "issued-area.json"
SCALE = DATA / "issued-calibration.json"
RULES = DATA / "project-rules.json"


@pytest.fixture
def example():
    return json.loads(RULES.read_bytes())


@pytest.fixture(scope="module")
def slab():
    return pdf_result(PDF, SCALE, TRACE)


def run_rules(tmp_path, example, measurement):
    path = tmp_path / "limits.json"
    path.write_text(json.dumps(example))
    return evaluate_rules(path, measurement)


def test_inclusive_boundaries_and_four_outcomes(tmp_path, example, slab):
    assert slab.value == 40 * 30 - 6 * 10 - 4 * 5
    base = example["rules"][0]
    example["rules"] = [
        dict(base, rule_id=name, **changes)
        for name, changes in [
            ("exact", {}),
            ("min", {"threshold": 1120.1, "tolerance": 0.1}),
            ("below", {"threshold": 1120.100001, "tolerance": 0.1}),
            ("max", {"formula": "maximum", "threshold": 1119.9, "tolerance": 0.1}),
            ("above", {"formula": "maximum", "threshold": 1119.899999, "tolerance": 0.1}),
            ("other", {"applicable_levels": ["Roof"]}),
            ("draft", {"review_status": "draft"}),
            ("provision", {"basis": "regulatory", "jurisdiction": "Example"}),
        ]
    ]
    report = run_rules(tmp_path, example, slab)
    assert {f.rule_id: f.status for f in report.findings} == {
        "exact": "pass",
        "min": "pass",
        "below": "fail",
        "max": "pass",
        "above": "fail",
        "other": "not_applicable",
        "draft": "needs_review",
        "provision": "needs_review",
    }


@pytest.mark.parametrize(
    "change",
    [
        {"review_status": "withdrawn"},
        {"basis": "regulatory"},
        {"project_spec": None},
        {"section": None},
        {"reviewer": None},
        {"applicable_levels": []},
        {"threshold": None},
        {"tolerance": None},
        {"operation": "pdf.length"},
        {"unit": None},
        {"unit": "m2"},
    ],
)
def test_missing_or_conflicting_rule_evidence(tmp_path, example, slab, change):
    example["rules"][0].update(change)
    finding = run_rules(tmp_path, example, slab).findings[0]
    assert finding.status == "needs_review" and finding.reason


@pytest.mark.parametrize(
    "change",
    [
        {"level": None},
        {"measurement_sha256": None},
        {"measurement_sha256": "0" * 64},
    ],
)
def test_unbound_level_cannot_pass(tmp_path, example, slab, change):
    example.update(change)
    assert run_rules(tmp_path, example, slab).findings[0].status == "needs_review"


@pytest.mark.parametrize(
    "change",
    [
        {"artifacts": []},
        {"scope": {"levels": ["Roof"]}},
        {"scope": {"exclusions": ["bay"]}},
        {"status": "review", "value": None, "reason": "Incomplete surface"},
    ],
)
def test_missing_trace_or_incomplete_scope(tmp_path, example, slab, change):
    actual = CoordinationResult.model_validate({**slab.model_dump(), **change})
    assert run_rules(tmp_path, example, actual).findings[0].status == "needs_review"


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": True},
        {"schema_version": 2},
        {"rules": []},
        {"tolerance": -1},
        {"threshold": float("inf")},
        {"threshold": False},
        {"formula": "arbitrary"},
        {"reviewer": " "},
        {"pass": True},
    ],
)
def test_invalid_rules(example, change):
    target = example if change.keys() & example.keys() else example["rules"][0]
    target.update(change)
    with pytest.raises(ValidationError):
        RuleSet.model_validate(example)


def test_duplicate_rule_id(example):
    example["rules"].append({**example["rules"][0], "version": "2"})
    with pytest.raises(ValidationError, match="one version"):
        RuleSet.model_validate(example)


def test_cli_replays_independent_inputs_and_rejects_forged_findings(tmp_path, capsys, example):
    rules = tmp_path / "spec.json"
    rules.write_bytes(RULES.read_bytes())
    output = tmp_path / "report.json"
    args = [
        "review-pdf-measurement",
        str(TRACE),
        "--source",
        str(PDF),
        "--calibration",
        str(SCALE),
        "--rules",
        str(rules),
    ]
    export = [*args, "--export-evidence", str(output)]
    verify = [*args, "--check-evidence", str(output)]
    assert main(export) == 0
    original = output.read_bytes()
    result = json.loads(original)
    assert result == json.loads(capsys.readouterr().out)
    assert result["ruleset"]["rules"][0]["version"] == "1"
    assert result["rules_sha256"] == hashlib.sha256(rules.read_bytes()).hexdigest()
    assert result["findings"][0]["status"] == "pass"
    assert result["measurement"]["value"] == 1120
    assert main(export) == 2
    assert output.read_bytes() == original
    assert main(verify) == 0
    result["findings"][0]["status"] = "fail"
    output.write_text(json.dumps(result))
    assert main(verify) == 2
    output.write_bytes(original)
    example["rules"][0].update(version="2", threshold=1200)
    rules.write_text(json.dumps(example))
    assert main(verify) == 2
    capsys.readouterr()
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["findings"][0]["status"] == "fail"
    rules.write_bytes(b'{"level":"Roof",' + RULES.read_bytes()[1:])
    assert main(args) == 2
    assert "duplicate field" in capsys.readouterr().err
    rules.write_bytes(RULES.read_bytes())
    assert main(verify) == 0
    assert output.read_bytes() == original
    marked = tmp_path / "ignored.pdf"
    assert main([*args, "--pdf", str(marked)]) == 2
    assert not marked.exists()


@pytest.mark.parametrize("number", ["1120.00000000000001", "1e-500", "9007199254740993"])
def test_rule_limits_cannot_round_into_a_pass(tmp_path, slab, number):
    path = tmp_path / "precision.json"
    path.write_text(RULES.read_text().replace("1120", number))
    with pytest.raises(ValueError, match="precision"):
        evaluate_rules(path, slab)
