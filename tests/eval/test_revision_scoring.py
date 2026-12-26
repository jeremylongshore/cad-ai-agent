import json
import subprocess
import sys
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import ezdxf
import pytest
from fpdf import FPDF
from scripts.check_revision_corpus import digest
from scripts.score_revision_run import main, timing

from cad_dxf_agent.core.takeoff_comparison import compare_takeoff

ROOT = Path(__file__).resolve().parents[2]


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2), encoding="utf8")
    return path


@pytest.fixture
def batch(tmp_path):
    def artifact(path):
        return {"path": path.name, "sha256": digest(path)}

    def pair(name, paths, formats, labels):
        return {
            "id": name,
            "provenance": "Seeded scoring regression",
            **{
                side: {**artifact(path), "format": fmt}
                for side, path, fmt in zip(("before", "after"), paths, formats, strict=True)
            },
            "reviews": [
                {
                    "reviewer": role,
                    **artifact(write_json(tmp_path / f"{name}-{role}.json", {"synthetic": role})),
                }
                for role in ("a", "b")
            ],
            "reconciled": artifact(
                write_json(tmp_path / f"{name}-labels.json", {"version": 1, "tasks": labels})
            ),
        }

    paths = []
    for role, length in (("issued", 10), ("revised", 14)):
        doc = ezdxf.new(units=ezdxf.units.FT)
        doc.layers.new("RAIL")
        entity = doc.modelspace().add_line((0, 0), (length, 0), dxfattribs={"layer": "RAIL"})
        paths.append(tmp_path / f"{role}.dxf")
        doc.saveas(paths[-1])
    anchors = [
        {"side": side, "location": f"Model/{entity.dxf.handle}"} for side in ("before", "after")
    ]
    rail = {
        "task": "scope-1",
        "outcome": "change",
        "material": "RAIL",
        "quantity": {"delta": 4, "unit": "ft"},
        "evidence": anchors,
    }
    native = pair(
        "rail", paths, ["native-dxf"] * 2, [{**rail, "impact": "high", "tolerance": 0.01}]
    )
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    pdf.text(20, 20, "Door opening D1")
    sheet = tmp_path / "sheet.pdf"
    pdf.output(sheet)
    control = {
        "task": "scope-2",
        "outcome": "unchanged",
        "material": "door",
        "evidence": [{"side": "after", "location": "p1/D1"}],
    }
    abstain = {"task": "scope-3", "outcome": "abstain"}
    paper = pair(
        "sheet",
        [sheet] * 2,
        ["vector-pdf"] * 2,
        [{**control, "impact": "normal"}, {**abstain, "impact": "normal"}],
    )
    paper["features"] = ["unchanged-control"]
    permission = artifact(
        write_json(tmp_path / "permission.json", {"scope": "generated test only"})
    )
    projects = [
        {"id": project, "split": "tuning", "permission": permission, "pairs": [case]}
        for project, case in (("office", native), ("shop", paper))
    ]
    manifest = write_json(tmp_path / "manifest.json", {"version": 1, "projects": projects})
    # Build the candidate's rail quantities and evidence from the actual CAD measurement.
    (measured,) = compare_takeoff(*paths, unit="ft").rows
    got = {
        "task": "scope-1",
        "outcome": "change",
        "material": measured.scope,
        "quantity": {"delta": measured.delta, "unit": measured.unit},
        "evidence": [
            {"side": side, "location": f"Model/{handle}"}
            for side, items in (("before", measured.before_items), ("after", measured.after_items))
            for item in items
            for handle in item.entity_handles
        ],
    }
    run = {
        "version": 1,
        "system": "seeded analyst workflow",
        "split": "tuning",
        "manifest_sha256": digest(manifest),
        "pairs": [
            {
                "project": "office",
                "pair": "rail",
                "elapsed_seconds": 30,
                "overhead_seconds": 5,
                "findings": [got],
            },
            {
                "project": "shop",
                "pair": "sheet",
                "elapsed_seconds": 90,
                "overhead_seconds": 15,
                "findings": [control, abstain],
            },
        ],
    }
    return manifest, run


def arguments(manifest, run, filename="run.json"):
    path = write_json(manifest.parent / filename, run)
    return [
        "--manifest",
        str(manifest),
        "--expect-manifest-sha256",
        digest(manifest),
        "--split",
        "tuning",
        "--run",
        str(path),
    ]


def test_real_cli_and_separate_project_format_denominators(batch):
    manifest, run = batch
    for wrong in (False, True):
        if wrong:
            run["pairs"][0]["findings"][0]["quantity"]["unit"] = "m"
        args = arguments(manifest, run, "wrong-unit.json" if wrong else "run.json")
        proc = subprocess.run(
            [sys.executable, "-m", "scripts.score_revision_run", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == int(wrong), proc.stderr
        report = json.loads(proc.stdout)
        write_json(manifest.parent / ("wrong-unit-report.json" if wrong else "report.json"), report)
        assert report["status"] == ("failed" if wrong else "passed")
        assert report["corpus_status"] == "incomplete" and report["split"] == "tuning"
        overall = report["overall"]
        metric = overall["quantity_error_by_unit"]["ft"]
        assert metric["expected"] == 1 and metric["comparable"] == 1 - wrong
        if wrong:
            assert metric["weighted_absolute_percentage_error"] is None
            assert metric["comparable_absolute_error"] is None
        else:
            assert Decimal(metric["weighted_absolute_percentage_error"]) == 0
        assert overall["counts"]["expected_tasks"] == 3
        assert overall["counts"]["exact_tasks"] == 3 - wrong
        assert overall["counts"]["high_impact_errors"] == wrong
        assert overall["elapsed_seconds"] == {"n": 2, "median": 60, "p90": 90}
        assert overall["overhead_seconds"] == {"n": 2, "median": 10, "p90": 15}
        assert overall["errors"] == ({"wrong_unit": 1} if wrong else {})
        assert report["by_format"]["vector-pdf -> vector-pdf"]["counts"]["correct_abstentions"] == 1
        assert report["by_project"]["office"]["counts"]["correct_quantities"] == 1 - wrong


def test_missing_high_impact_and_unsupported_remain_in_denominators(batch, capsys):
    manifest, run = batch
    run["pairs"].pop(0)
    findings = run["pairs"][0]["findings"]
    findings[0] = {"task": "scope-2", "outcome": "unsupported"}
    findings.append({"task": "unmatched-finding", "outcome": "change", "material": "door"})
    assert main(arguments(manifest, run)) == 1
    report = json.loads(capsys.readouterr().out)
    overall = report["overall"]
    assert overall["quantity_error_by_unit"]["ft"] == {
        "expected": 1,
        "comparable": 0,
        "reference_magnitude": "4",
        "comparable_absolute_error": None,
        "weighted_absolute_percentage_error": None,
    }
    assert overall["missing_pairs"] == 1 and overall["elapsed_seconds"]["n"] == 1
    assert overall["counts"]["expected_tasks"] == 3 and overall["counts"]["answered_tasks"] == 1
    assert (
        overall["counts"]["high_impact_errors"] == 1
        and overall["counts"]["expected_quantities"] == 1
    )
    assert overall["counts"]["reported_changes"] == 1 and overall["counts"]["matched_changes"] == 0
    assert overall["errors"] == {"missing": 1, "unsupported": 1, "unexpected": 1}
    assert report["by_project"]["office"]["elapsed_seconds"] == {
        "n": 0,
        "median": None,
        "p90": None,
    }
    assert report["pairs"][0]["errors"] == [
        {"task": "scope-1", "impact": "high", "errors": ["missing"]}
    ]


def test_material_localization_sign_and_noise_tolerance(batch, capsys):
    manifest, run = batch
    rail = run["pairs"][0]["findings"][0]
    rail["quantity"]["delta"] = 4.005
    assert main(arguments(manifest, run)) == 0
    capsys.readouterr()
    rail["evidence"] = [rail["evidence"][0]]
    rail["material"] = "door"
    rail["quantity"]["delta"] = -4
    assert main(arguments(manifest, run)) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["overall"]["errors"] == {
        "wrong_delta": 1,
        "wrong_location": 1,
        "wrong_material": 1,
    }


@pytest.mark.parametrize(
    "mutation",
    [
        "pin",
        "split",
        "extra_pair",
        "duplicate_pair",
        "duplicate_finding",
        "duplicate_label",
        "label_drift",
        "nonfinite",
        "negative_overhead",
        "excess_overhead",
    ],
)
def test_unscorable_runs_fail_closed(batch, capsys, mutation):
    manifest, run = batch
    first = run["pairs"][0]
    if mutation == "pin":
        run["manifest_sha256"] = "0" * 64
    elif mutation == "split":
        run["split"] = "blind"
    elif mutation == "extra_pair":
        first["project"] = "unknown"
    elif mutation == "duplicate_pair":
        run["pairs"].append(deepcopy(first))
    elif mutation == "duplicate_finding":
        first["findings"] *= 2
    elif mutation in ("duplicate_label", "label_drift"):
        path = manifest.parent / "rail-labels.json"
        data = json.loads(path.read_text())
        data["tasks"] *= 2
        write_json(path, data)
        if mutation == "duplicate_label":
            doc = json.loads(manifest.read_text())
            doc["projects"][0]["pairs"][0]["reconciled"]["sha256"] = digest(path)
            write_json(manifest, doc)
            run["manifest_sha256"] = digest(manifest)
    else:
        first["overhead_seconds"] = {
            "nonfinite": float("inf"),
            "negative_overhead": -1,
            "excess_overhead": 31,
        }[mutation]
    assert main(arguments(manifest, run)) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "invalid"


def test_split_excludes_other_project_and_rejects_its_observations(batch, capsys):
    manifest, run = batch
    data = json.loads(manifest.read_text())
    data["projects"][1]["split"] = "blind"
    write_json(manifest, data)
    run["manifest_sha256"] = digest(manifest)
    assert main(arguments(manifest, run)) == 2
    assert "outside selected split" in capsys.readouterr().out
    run["pairs"].pop()
    assert main(arguments(manifest, run)) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["overall"]["pairs"] == 1 and list(report["by_project"]) == ["office"]
    assert report["overall"]["rates"]["abstention_recall"] is None


def test_exact_decimal_tolerance_in_source_unit(batch, capsys):
    manifest, run = batch
    path = manifest.parent / "rail-labels.json"
    labels = json.loads(path.read_text())
    labels["tasks"][0]["quantity"]["delta"] = 4.02
    write_json(path, labels)
    doc = json.loads(manifest.read_text())
    doc["projects"][0]["pairs"][0]["reconciled"]["sha256"] = digest(path)
    write_json(manifest, doc)
    run["manifest_sha256"] = digest(manifest)
    run["pairs"][0]["findings"][0]["quantity"]["delta"] = 4.03
    assert main(arguments(manifest, run)) == 0
    overall = json.loads(capsys.readouterr().out)["overall"]
    assert overall["rates"]["quantity_accuracy"] == 1
    assert Decimal(overall["quantity_error_by_unit"]["ft"]["comparable_absolute_error"]) == Decimal(
        "0.01"
    )


def test_pooled_quantity_error_by_unit_and_partial_coverage(batch, capsys):
    manifest, run = batch
    frozen = json.loads(manifest.read_text())
    reference_path = manifest.parent / "sheet-labels.json"
    reference = json.loads(reference_path.read_text())
    prototype = run["pairs"][1]["findings"][0]
    observations = run["pairs"][1]["findings"]
    for task, expected, actual, unit in (
        ("removed", -96, -96.25, "ft"),
        ("unchanged-length", 0, 1.5, "ft"),
        ("unchanged-count", 0, 1, "ea"),
        ("reversed", -10, 11, "m"),
    ):
        base = {**prototype, "task": task}
        reference["tasks"].append(
            {
                **base,
                "impact": "normal",
                "outcome": "change" if expected else "unchanged",
                "quantity": {"delta": expected, "unit": unit},
            }
        )
        observations.append(
            {**base, "outcome": "change", "quantity": {"delta": actual, "unit": unit}}
        )
    write_json(reference_path, reference)
    frozen["projects"][1]["pairs"][0]["reconciled"]["sha256"] = digest(reference_path)
    write_json(manifest, frozen)
    run["manifest_sha256"] = digest(manifest)
    run["pairs"][0]["findings"][0]["quantity"]["delta"] = 4.25
    assert main(arguments(manifest, run)) == 1
    report = json.loads(capsys.readouterr().out)
    metrics = report["overall"]["quantity_error_by_unit"]
    ft = metrics["ft"]
    assert ft["expected"] == ft["comparable"] == 3
    assert Decimal(ft["reference_magnitude"]) == 100
    assert Decimal(ft["comparable_absolute_error"]) == 2
    assert Decimal(ft["weighted_absolute_percentage_error"]) == 2
    assert Decimal(metrics["m"]["weighted_absolute_percentage_error"]) == 210
    assert metrics["ea"]["weighted_absolute_percentage_error"] is None
    assert Decimal(metrics["ea"]["comparable_absolute_error"]) == 1
    native = report["by_format"]["native-dxf -> native-dxf"]["quantity_error_by_unit"]
    assert native == report["by_project"]["office"]["quantity_error_by_unit"]
    assert native == report["pairs"][0]["quantity_error_by_unit"]
    assert Decimal(native["ft"]["weighted_absolute_percentage_error"]) == Decimal("6.25")

    omitted = next(
        i for i, finding in enumerate(observations) if finding["task"] == "unchanged-length"
    )
    observations[omitted] = {"task": "unchanged-length", "outcome": "unsupported"}
    assert main(arguments(manifest, run)) == 1
    partial = json.loads(capsys.readouterr().out)["overall"]["quantity_error_by_unit"]
    assert partial["ft"]["expected"] == 3 and partial["ft"]["comparable"] == 2
    assert partial["ft"]["weighted_absolute_percentage_error"] is None
    assert Decimal(partial["ft"]["comparable_absolute_error"]) == Decimal("0.5")
    assert partial["m"] == metrics["m"]


def test_compare_matched_review_times_through_cli(batch):
    manifest, candidate = batch
    baseline = deepcopy(candidate)
    baseline["system"] = "seeded baseline"
    rail, sheet = baseline["pairs"]
    baseline["pairs"].reverse()
    rail.update(elapsed_seconds=50, overhead_seconds=7)
    sheet.update(elapsed_seconds=60, overhead_seconds=10)

    def compare(name, expected_exit):
        path = write_json(manifest.parent / "baseline.json", baseline)
        args = arguments(manifest, candidate) + ["--baseline-run", str(path)]
        proc = subprocess.run(
            [sys.executable, "-m", "scripts.score_revision_run", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == expected_exit, proc.stderr
        report = json.loads(proc.stdout)
        write_json(manifest.parent / f"{name}-report.json", report)
        assert report["baseline"]["run_sha256"] == digest(path)
        assert report["candidate"]["run_sha256"] == digest(manifest.parent / "run.json")
        return report

    clean = compare("clean", 0)
    both = clean["paired_timing"]["both_correct"]
    assert both == clean["paired_timing"]["both_attempted"]
    assert both["elapsed_seconds_saved"] == {"n": 2, "median": -5, "p90": 20}
    assert both["overhead_seconds_saved"] == {"n": 2, "median": -1.5, "p90": 2}
    assert clean["paired_timing"]["expected_pairs"] == 2

    # A fast but incorrect baseline must stay visible without entering correct-job timings.
    rail.update(elapsed_seconds=0, overhead_seconds=0)
    rail["findings"][0]["quantity"]["unit"] = "m"
    failed = compare("wrong-unit", 1)
    assert failed["baseline"]["overall"]["errors"] == {"wrong_unit": 1}
    assert failed["candidate"]["status"] == "passed" and failed["status"] == "failed"
    times = failed["paired_timing"]
    assert times["both_attempted"]["elapsed_seconds_saved"]["n"] == 2
    assert times["both_correct"]["elapsed_seconds_saved"] == {"n": 1, "median": -30, "p90": -30}
    assert times["pairs"][0]["baseline_status"] == "failed"

    # The baseline skips the sheet; the candidate skips the rail.
    baseline["pairs"].remove(sheet)
    candidate["pairs"].pop(0)
    missing = compare("disjoint", 1)["paired_timing"]
    assert [(p["candidate_status"], p["baseline_status"]) for p in missing["pairs"]] == [
        ("missing", "failed"),
        ("passed", "missing"),
    ]
    assert all(p["elapsed_seconds_saved"] is None for p in missing["pairs"])
    assert missing["both_correct"] == missing["both_attempted"]
    assert missing["both_correct"]["elapsed_seconds_saved"] == {"n": 0, "median": None, "p90": None}


@pytest.mark.parametrize("field,value", [("split", "blind"), ("manifest_sha256", "0" * 64)])
def test_mismatched_baseline_invalidates_comparison(batch, capsys, field, value):
    manifest, run = batch
    baseline = write_json(manifest.parent / "other.json", {**run, field: value})
    assert main([*arguments(manifest, run), "--baseline-run", str(baseline)]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "invalid"


def test_median_of_opposite_signed_time_savings_remains_finite():
    assert timing([-1.7e308, 1.7e308]) == {"n": 2, "median": 0, "p90": 1.7e308}
