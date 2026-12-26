import json
from copy import deepcopy
from pathlib import Path

import ezdxf
from fpdf import FPDF
from PIL import Image
from scripts.check_revision_corpus import Manifest, audit, digest, main, smoke_inventory


def artifact(path):
    return {"path": path.name, "sha256": digest(path)}


def pair_files(folder, name="pair"):
    for role in ("permission", "a", "b", "reconciled"):
        (folder / role).write_text(f"Test evidence for {role}.")
    drawing = ezdxf.new()
    line = drawing.modelspace().add_line((0, 0), (1, 0))
    before, after = (folder / f"{name}-{side}.dxf" for side in ("before", "after"))
    drawing.saveas(before)
    line.dxf.end = (2, 0)
    drawing.saveas(after)
    return {
        "id": name,
        "provenance": "generated for this test",
        "before": {**artifact(before), "format": "native-dxf"},
        "after": {**artifact(after), "format": "native-dxf"},
        "reviews": [{**artifact(folder / who), "reviewer": who} for who in ("a", "b")],
        "reconciled": artifact(folder / "reconciled"),
    }


def project(folder, case, split="tuning"):
    return {
        "id": split,
        "split": split,
        "permission": artifact(folder / "permission"),
        "pairs": [case],
    }


def test_smoke_inventory_is_separate_from_independent_benchmark(capsys):
    assert main(["--smoke"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["independent_benchmark_pairs"] == 0
    assert {r["kind"] for r in data["cases"]} == {
        "upstream-seeded fixture",
        "synthetic fixture",
        "walkthrough",
    }
    for row in data["cases"]:
        assert len(row["before_sha256"]) == len(row["after_sha256"]) == 64


def test_private_manifest_freeze_drift_and_review_records(tmp_path, capsys):
    case = pair_files(tmp_path)
    manifest = {"version": 1, "projects": [project(tmp_path, case)]}
    path = tmp_path / "private.json"
    path.write_text(json.dumps(manifest))
    pin = digest(path)
    assert main(["--manifest", str(path), "--expect-manifest-sha256", pin]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["eligible_pairs"] == 1 and data["manifest_sha256"] == pin
    assert data["remaining"]["projects"] == 5 and data["remaining"]["pairs"] == 29
    (tmp_path / case["before"]["path"]).write_bytes(b"changed")
    assert main(["--manifest", str(path)]) == 1
    changed = json.loads(capsys.readouterr().out)
    assert changed["eligible_pairs"] == 0
    assert "before: SHA-256 mismatch" in changed["findings"][0]["issues"]
    manifest["projects"][0]["split"] = "blind"
    path.write_text(json.dumps(manifest))
    assert main(["--manifest", str(path), "--expect-manifest-sha256", pin]) == 2
    assert "frozen" in capsys.readouterr().out


def test_cross_split_reuse_detected_even_with_wrong_recorded_hash(tmp_path):
    first = pair_files(tmp_path, "one")
    second = pair_files(tmp_path, "two")
    second["before"] = {**first["after"], "sha256": "0" * 64}
    data = Manifest.model_validate(
        {"version": 1, "projects": [project(tmp_path, first), project(tmp_path, second, "blind")]}
    )
    report = audit(data, tmp_path, smoke_inventory())
    assert report["eligible_pairs"] == 0
    assert all(
        "drawing appears in both tuning and blind splits" in f["issues"] for f in report["findings"]
    )


def test_controls_duplicates_and_missing_independent_observations(tmp_path):
    case = pair_files(tmp_path)
    case["after"] = case["before"]
    case["features"] = ["unchanged-control"]
    data = {"version": 1, "projects": [project(tmp_path, case)]}
    assert audit(Manifest.model_validate(data), tmp_path, smoke_inventory())["eligible_pairs"] == 1
    other = deepcopy(case)
    other["id"] = "duplicate"
    other["reviews"][1] = {**other["reviews"][0], "reviewer": "B"}
    other.pop("reconciled")
    data["projects"][0]["pairs"].append(other)
    report = audit(Manifest.model_validate(data), tmp_path, smoke_inventory())
    assert report["eligible_pairs"] == 0
    issues = next(f["issues"] for f in report["findings"] if f["pair"] == "duplicate")
    assert {
        "duplicate drawing pair",
        "reviewers reference the same observation file",
        "reconciled labels: missing record",
    } <= set(issues)


def test_smoke_drawings_and_generated_labels_cannot_count_under_new_names(tmp_path):
    case = pair_files(tmp_path)
    fixture = Path(__file__).parents[1] / "fixtures/revision/clean"
    for slot, filename in [("before", "master.dxf"), ("reconciled", "expected.json")]:
        renamed = tmp_path / f"private-{filename}"
        renamed.write_bytes((fixture / filename).read_bytes())
        case[slot].update(artifact(renamed))
    data = Manifest.model_validate({"version": 1, "projects": [project(tmp_path, case)]})
    report = audit(data, tmp_path, smoke_inventory())
    assert report["eligible_pairs"] == 0
    assert set(report["findings"][0]["issues"]) == {
        "before: matches a public smoke drawing",
        "reconciled labels match a generated smoke golden",
    }


def test_previously_published_standalone_pdf_cannot_be_counted_as_blind(tmp_path):
    case = pair_files(tmp_path)
    published = Path(__file__).parents[1] / "fixtures/test_pdfs/structural_plan.pdf"
    renamed = tmp_path / "submitted.pdf"
    renamed.write_bytes(published.read_bytes())
    case["before"] = {**artifact(renamed), "format": "vector-pdf"}
    data = Manifest.model_validate({"version": 1, "projects": [project(tmp_path, case, "blind")]})
    report = audit(data, tmp_path, smoke_inventory())
    assert report["eligible_pairs"] == 0
    assert "before: matches a public smoke drawing" in report["findings"][0]["issues"]


def test_satisfying_all_targets_and_schema_error_do_not_disclose_private_paths(tmp_path, capsys):
    base = pair_files(tmp_path)
    projects = []
    for i in range(6):
        item = project(tmp_path, base, "blind" if i < 2 else "tuning")
        item.update(id=f"project-{i}", pairs=[])
        for j in range(5):
            case = deepcopy(base)
            case["id"] = str(j)
            # Each test PDF contains a different page marking. The format classification
            # and reviewer records here exercise the intake contract only.
            for side in ("before", "after"):
                path = tmp_path / f"{i}-{j}-{side}.pdf"
                if j == 0:
                    with Image.new(
                        "RGB", (16, 16), (i * 30, 40, 90 if side == "before" else 10)
                    ) as image:
                        image.save(path, "PDF")
                else:
                    pdf = FPDF()
                    pdf.add_page()
                    pdf.set_font("Helvetica", size=12)
                    pdf.text(40, 40, path.stem)
                    pdf.output(path)
                case[side] = {**artifact(path), "format": "vector-pdf" if j else "scanned-pdf"}
            if j == 1:
                case["after"] = case["before"]
                case["features"] = ["unchanged-control"]
            if j == 2:
                case["features"] = ["mixed-scales", "renamed-sheets"]
            if j == 3:
                case["after"] = base["after"] if i >= 2 else base["before"]
            item["pairs"].append(case)
        projects.append(item)
    manifest = {"version": 1, "projects": projects}
    path = tmp_path / "private.json"
    path.write_text(json.dumps(manifest))
    assert main(["--manifest", str(path)]) == 0
    verified = json.loads(capsys.readouterr().out)
    assert verified["status"] == "verified" and verified["pairs_by_split"] == {
        "blind": 10,
        "tuning": 20,
    }
    base["reviews"][0]["path"] = None
    projects[0]["pairs"] = [base]
    path.write_text(json.dumps(manifest))
    assert main(["--manifest", str(path)]) == 2
    invalid = capsys.readouterr().out
    assert str(tmp_path) not in invalid and "generated for this test" not in invalid


def test_freeze_pins_a_draft_in_another_directory_and_preserves_existing_files(tmp_path, capsys):
    case = pair_files(tmp_path)
    project_record = project(tmp_path, case)
    for ref in (
        case["before"],
        case["after"],
        *case["reviews"],
        case["reconciled"],
        project_record["permission"],
    ):
        ref.pop("sha256")
    draft = tmp_path / "draft.json"
    draft.write_text(json.dumps({"version": 1, "projects": [project_record]}))
    original = draft.read_bytes()
    output = tmp_path / "snapshots" / "frozen.json"
    assert main(["--manifest", str(draft), "--freeze-to", str(output)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["eligible_pairs"] == 1 and report["frozen_sha256"] == digest(output)
    assert draft.read_bytes() == original
    assert (
        main(["--manifest", str(output), "--expect-manifest-sha256", report["frozen_sha256"]]) == 1
    )
    verified = json.loads(capsys.readouterr().out)
    assert verified["findings"] == [] and verified["eligible_pairs"] == 1
    assert main(["--manifest", str(draft), "--freeze-to", str(output)]) == 2
    assert "already exists" in capsys.readouterr().out
    assert digest(output) == report["frozen_sha256"]
    (tmp_path / "permission").write_text("Changed evidence.")
    next_copy = tmp_path / "changed.json"
    assert main(["--manifest", str(output), "--freeze-to", str(next_copy)]) == 1
    changed = json.loads(capsys.readouterr().out)
    assert changed["findings"][0]["issues"] == ["permission: SHA-256 mismatch"]
    assert not next_copy.exists()


def test_ambiguous_split_declarations_are_rejected(tmp_path, capsys):
    case = pair_files(tmp_path)
    before = project(tmp_path, case)
    after = {**before, "id": before["id"].upper(), "split": "blind"}
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"version": 1, "projects": [before, after]}))
    assert main(["--manifest", str(manifest)]) == 2
    assert "entire project to one split" in capsys.readouterr().out
    manifest.write_text(
        json.dumps(before).replace('"split": "tuning"', '"split":"blind","split":"tuning"')
    )
    assert main(["--manifest", str(manifest)]) == 2
    assert "repeated JSON field" in capsys.readouterr().out
