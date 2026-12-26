"""Synthetic intake contracts only. No example in this file is benchmark evidence."""

import json
from copy import deepcopy
from pathlib import Path

import ezdxf
import pytest
from fpdf import FPDF
from PIL import Image
from scripts.check_evaluation_corpus import METRICS, main
from scripts.check_revision_corpus import digest
from scripts.check_revision_corpus import main as revision_main

ROOT = Path(__file__).resolve().parents[2]


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return {"path": path.name, "sha256": digest(path)}


def reviews(folder, name):
    return [
        {"reviewer": r, **write(folder / f"{name}-{r}", {"case": name, "observer": r})}
        for r in ("A", "B")
    ]


@pytest.fixture
def intake(tmp_path):
    def drawing(name):
        path = tmp_path / name
        doc = ezdxf.new()
        doc.modelspace().add_line((0, 0), (len(name), 0))
        doc.saveas(path)
        return {"path": name, "format": "native-dxf", "sha256": digest(path)}

    permission = write(tmp_path / "rights", {"scope": "synthetic test"})
    pair = dict(
        id="pair",
        provenance="synthetic",
        before=drawing("a.dxf"),
        after=drawing("bb.dxf"),
        reviews=reviews(tmp_path, "pair"),
        reconciled=write(tmp_path / "gold", {"pair": 1}),
    )
    rev = dict(id="legacy", split="tuning", permission=permission, pairs=[pair])
    base = write(tmp_path / "base.json", {"version": 1, "projects": [rev]})
    roles = {}
    for name in ("beam", "duct"):
        data = (ROOT / f"src/cad_dxf_agent/bim/examples/{name}.ifc").read_bytes()
        path = tmp_path / f"{name}.ifc"
        path.write_bytes(data.replace(b"Coordination example", b"Test model"))
        roles[name] = {"path": path.name}
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    pdf.text(40, 40, "Private test page")
    pdf.output(tmp_path / "page.pdf")

    def case(kind, **inputs):
        hashes = {name: digest(tmp_path / item["path"]) for name, item in inputs.items()}
        labels = dict(
            project="trial",
            case=kind,
            inputs=hashes,
            unit="m",
            tolerance=0.01,
            locations=["test location"],
            expected="synthetic answer",
        )
        if kind == "scan":
            inputs["page"] = labels["page"] = 1
        return dict(
            id=kind,
            kind=kind,
            provenance="synthetic",
            **inputs,
            reviews=reviews(tmp_path, kind),
            reconciled=write(tmp_path / f"{kind}.json", labels),
        )

    cases = [
        case("ifc", reference=roles["beam"], moving=roles["duct"]),
        case("scan", sheet={"path": "page.pdf", "format": "mixed-pdf"}),
        case("edit", drawing=drawing("edit.dxf"), prompt=write(tmp_path / "prompt", "move line")),
    ]
    return dict(
        version=1,
        revisions=base,
        projects=[
            dict(id="legacy", split="tuning", groups=["template"]),
            dict(
                id="trial",
                split="blind",
                groups=[],
                local_evaluation=True,
                permission=permission,
                permitted_providers=[],
                cases=cases,
            ),
        ],
    )


def run(tmp_path, intake, capsys, code=1):
    draft = tmp_path / "draft.json"
    write(draft, intake)
    dest = tmp_path / "nested" / "frozen.json"
    assert main(["--manifest", str(draft), "--freeze-to", str(dest)]) == code
    raw = capsys.readouterr().out
    assert str(tmp_path) not in raw and "synthetic answer" not in raw
    report = json.loads(raw)
    if code != 2:
        assert dest.exists() == ("frozen_sha256" in report)
    return report


def test_relocatable_freeze_replay_no_overwrite_and_drift(tmp_path, intake, capsys, monkeypatch):
    report = run(tmp_path, intake, capsys)
    dest = tmp_path / "nested/frozen.json"
    assert digest(dest) == report["frozen_sha256"]
    assert report["revisions"]["eligible_pairs"] == 1
    assert report["missing_blind"] == []
    for kind in ("ifc", "scan", "edit"):
        assert report["counts"][kind]["blind"] == {"submitted": 1, "eligible": 1, "excluded": 0}
    assert run(tmp_path, intake, capsys, 2)["status"] == "invalid"
    args = ["--manifest", str(dest), "--expect-manifest-sha256", report["frozen_sha256"]]
    assert main(args) == 1
    replay = json.loads(capsys.readouterr().out)
    assert replay["counts"] == report["counts"] and replay["metrics"] == METRICS
    with monkeypatch.context() as patch:
        patch.setitem(METRICS["scan"], "time", "omit failed attempts")
        assert main(args) == 2
        assert "metrics" in capsys.readouterr().out
    (tmp_path / "prompt").write_text("replacement prompt")
    assert main(args) == 1
    changed = json.loads(capsys.readouterr().out)
    assert changed["missing_blind"] == ["edit"]
    assert "prompt: SHA-256 mismatch" in changed["findings"][0]["issues"]
    (tmp_path / "base.json").write_text("{}")
    assert main(args) == 2 and "revision manifest" in capsys.readouterr().out
    dest.write_bytes(dest.read_bytes() + b" ")
    assert main(args) == 2 and "frozen" in capsys.readouterr().out


@pytest.mark.parametrize("fault", ["template", "input", "observation"])
def test_cross_corpus_leak_excludes_both_sides(tmp_path, intake, capsys, fault):
    blind = intake["projects"][1]
    if fault == "template":
        blind["groups"] = ["TEMPLATE"]
    if fault == "input":
        (tmp_path / "edit.dxf").write_bytes((tmp_path / "bb.dxf").read_bytes())
    if fault == "observation":
        (tmp_path / "edit-A").write_bytes((tmp_path / "pair-A").read_bytes())
    report = run(tmp_path, intake, capsys)
    assert report["revisions"]["eligible_pairs"] == 0
    assert report["counts"]["edit"]["blind"]["eligible"] == 0
    assert "frozen_sha256" not in report


@pytest.mark.parametrize(
    ("fault", "reason"),
    [
        ("permission", "missing record"),
        ("scope", "local evaluation"),
        ("identity", "distinct reviewers"),
        ("copy", "same observation"),
        ("public", "public regression"),
        ("schema", "STEP header"),
        ("page", "identify this case"),
        ("label", "invalid reconciled"),
        ("dup", "duplicate task"),
        ("alias", "evidence reused"),
        ("units", "invalid reconciled"),
        ("format", "mixed PDF"),
    ],
)
def test_unusable_evidence_blocks_freeze(tmp_path, intake, capsys, fault, reason):
    project = intake["projects"][1]
    model, scan, edit = project["cases"]
    if fault == "permission":
        del project["permission"]
    if fault == "scope":
        project["local_evaluation"] = False
        project["permitted_providers"] = ["fixture"]
    if fault == "identity":
        model["reviews"][1]["reviewer"] = "a "
    if fault == "copy":
        (tmp_path / "scan-B").write_bytes((tmp_path / "scan-A").read_bytes())
    if fault == "public":
        (tmp_path / "beam.ifc").write_bytes(
            (ROOT / "src/cad_dxf_agent/bim/examples/beam.ifc").read_bytes()
        )
    if fault == "schema":
        (tmp_path / "duct.ifc").write_text("ISO-10303-21; FILE_SCHEMA(('IFC2X3'));")
    if fault == "page":
        scan["page"] = 2
    if fault == "label":
        edit["reconciled"] = write(tmp_path / "edit.json", {})
    if fault == "units":
        labels = json.loads((tmp_path / "edit.json").read_bytes())
        labels["tolerance"] = -1
        edit["reconciled"] = write(tmp_path / "edit.json", labels)
    if fault == "dup":
        copy = deepcopy(model)
        copy.update(id="reversed", reference=model["moving"], moving=model["reference"])
        project["cases"].append(copy)
    if fault == "alias":
        edit["reviews"][0] = scan["reviews"][0]
    if fault == "format":
        scan["sheet"]["format"] = "vector-pdf"
    report = run(tmp_path, intake, capsys)
    assert "frozen_sha256" not in report
    assert any(reason in issue for row in report["findings"] for issue in row["issues"])


def test_revision_checker_rejects_different_names_with_identical_review_bytes(
    tmp_path, intake, capsys
):
    path = tmp_path / "base.json"
    base = json.loads(path.read_bytes())
    copied = tmp_path / "pair-B"
    copied.write_bytes((tmp_path / "pair-A").read_bytes())
    base["projects"][0]["pairs"][0]["reviews"][1]["sha256"] = digest(copied)
    write(path, base)
    assert revision_main(["--manifest", str(path)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["eligible_pairs"] == 0
    assert "same observation" in report["findings"][0]["issues"][0]


def test_project_cannot_move_and_errors_omit_private_paths(tmp_path, intake, capsys):
    intake["projects"][0]["split"] = "blind"
    assert "split" in run(tmp_path, intake, capsys, 2)["error"]
    intake["projects"][1]["cases"][0]["kind"] = str(tmp_path)
    assert run(tmp_path, intake, capsys, 2)["status"] == "invalid"


def test_all_families_and_revision_targets_verify_together(tmp_path, intake, capsys):
    """Exercise the denominator boundaries with scripted controls outside the real intake."""
    path = tmp_path / "base.json"
    base = json.loads(path.read_bytes())
    first = base["projects"].pop()
    example = first["pairs"][0]
    for i in range(6):
        project_id = "legacy" if i == 0 else f"group-{i}"
        split = "tuning" if i < 4 else "blind"
        if i:
            intake["projects"].append(dict(id=project_id, split=split, groups=[]))
        pairs = []
        for j in range(5):
            name = f"p{i}-{j}"
            pdf = FPDF()
            pdf.add_page()
            pdf.set_font("Helvetica", size=12)
            pdf.text(40, 40, name)
            sheet = tmp_path / f"{name}.pdf"
            pdf.output(sheet)
            record = {"path": sheet.name, "sha256": digest(sheet), "format": "vector-pdf"}
            if j == 0:
                with Image.new("RGB", (16, 16), (i * 24, 95, 20)) as image:
                    image.save(sheet, "PDF")
                record.update(format="scanned-pdf", sha256=digest(sheet))
            pairs.append(
                dict(
                    id=name,
                    provenance="synthetic intake",
                    before=record,
                    after=example["after"] if i == 0 else record,
                    features=["unchanged-control", "mixed-scales", "renamed-sheets"],
                    reviews=reviews(tmp_path, name),
                    reconciled=write(tmp_path / f"{name}-label", {"case": name}),
                )
            )
        base["projects"].append(
            dict(id=project_id, split=split, permission=first["permission"], pairs=pairs)
        )
    intake["revisions"] = write(path, base)
    report = run(tmp_path, intake, capsys, code=0)
    assert report["status"] == "verified"
    assert report["revisions"]["pairs_by_split"] == {"tuning": 20, "blind": 10}
    assert report["revisions"]["eligible_projects"] == 6
    assert report["input_sha256"][0]["inputs"]["moving"] == digest(tmp_path / "duct.ifc")
    frozen = tmp_path / "nested/frozen.json"
    assert (
        main(["--manifest", str(frozen), "--expect-manifest-sha256", report["frozen_sha256"]]) == 0
    )
    assert json.loads(capsys.readouterr().out)["counts"] == report["counts"]


def test_revision_pin_required_before_supplement_freeze(tmp_path, intake, capsys):
    del intake["revisions"]["sha256"]
    assert "SHA-256" in run(tmp_path, intake, capsys, 2)["error"]
    assert not (tmp_path / "nested/frozen.json").exists()


def test_split_leak_from_an_ineligible_supplement_still_excludes_the_other(
    tmp_path, intake, capsys
):
    project = deepcopy(intake["projects"][1])
    project.update(id="tune", split="tuning", local_evaluation=False)
    edit = project["cases"][2]
    edit["prompt"] = write(tmp_path / "extra-prompt", "another edit")
    edit["reviews"] = reviews(tmp_path, "another")
    edit["reconciled"] = None
    project["cases"] = [edit]
    intake["projects"].append(project)
    report = run(tmp_path, intake, capsys)
    assert report["missing_blind"] == ["edit"]
    for split in ("blind", "tuning"):
        assert report["counts"]["edit"][split]["excluded"] == 1
    assert all("input spans tuning and blind splits" in f["issues"] for f in report["findings"])
