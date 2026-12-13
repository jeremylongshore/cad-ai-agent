import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import ezdxf
import pytest
from fpdf import FPDF
from scripts.check_revision_corpus import digest
from scripts.score_revision_run import main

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
    assert json.loads(capsys.readouterr().out)["overall"]["rates"]["quantity_accuracy"] == 1
