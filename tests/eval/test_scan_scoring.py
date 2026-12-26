"""Synthetic controls for the manual scan baseline. No human trial results."""

import json
from contextlib import closing
from copy import deepcopy
from pathlib import Path

import ezdxf
import pypdfium2 as pdfium
import pytest
from fpdf import FPDF
from PIL import Image
from scripts.check_evaluation_corpus import main as intake_main
from scripts.check_revision_corpus import digest
from scripts.score_scan_run import main, replay

from cad_dxf_agent.core.redline_location import locate_redline
from tests.eval.test_evaluation_corpus import reviews, write


def export(root, name, offset=0, count=4):
    controls = [
        ((x, y), (x + 100 + offset, 500 - y))
        for x, y in [(10, 10), (270, 10), (270, 210), (10, 210)][:count]
    ]
    result = locate_redline(root / "detail.pdf", root / "model.dxf", 1, 1, controls)
    return write(root / name, result.model_dump(mode="json"))


def setup_pages(root):
    doc = ezdxf.new()
    doc.units = ezdxf.units.MM
    for x in (290, 1290):
        doc.modelspace().add_line((x, 420), (x + 10, 420))
    doc.saveas(root / "model.dxf")
    model = dict(path="model.dxf", format="native-dxf", sha256=digest(root / "model.dxf"))
    permission = write(root / "rights", "private synthetic controls")
    projects, observations = [], []
    for name in ("detail", "unreadable"):
        pdf = FPDF(unit="pt", format=(240, 300))
        pdf.add_page()
        pdf.image(Image.new("RGB", (240, 300), "grey"), 0, 0, 240, 300)
        pdf.text_annotation(80, 90, "private comment", w=20, h=10)
        with closing(pdfium.PdfDocument(bytes(pdf.output()))) as source:
            if name == "detail":
                with closing(source[0]) as page:
                    page.set_cropbox(10, 10, 230, 290)
                    page.set_rotation(90)
            source.save(root / f"{name}.pdf")
        sheet = dict(path=f"{name}.pdf", format="scanned-pdf", sha256=digest(root / f"{name}.pdf"))
        # Rotated annotation is (190,70) to (200,90). Native XY = (x+100,500-y).
        detail = name == "detail"
        rubric = dict(
            decision="locate" if detail else "abstain",
            slot=1,
            model_corners=[[290, 430], [300, 430], [300, 410], [290, 410]] if detail else None,
            repeated_detail=detail,
            unreadable=not detail,
            conflicting_inset=detail,
            scale_count=2 if detail else 0,
            title_region=[10, 10, 40, 25] if detail else None,
            skew_degrees=-1.5,
        )
        labels = dict(
            project=name,
            case="task",
            inputs=dict(sheet=sheet["sha256"], model=model["sha256"]),
            page=1,
            unit="millimeters",
            tolerance=0.01,
            locations=["private detail"],
            expected="independent review",
            scan=rubric,
        )
        case = dict(
            kind="scan",
            id="task",
            page=1,
            provenance="synthetic",
            sheet=sheet,
            model=model,
            reviews=reviews(root, name),
            reconciled=write(root / f"{name}.json", labels),
        )
        projects.append(
            dict(
                id=name,
                split="blind",
                groups=[],
                local_evaluation=True,
                permission=permission,
                cases=[case],
            )
        )
        observations.append(
            dict(
                project=name,
                case="task",
                sheet_sha256=sheet["sha256"],
                model_sha256=model["sha256"],
                page=1,
                slot=1,
                decision="accept" if detail else "abstain",
                clicks=11 if detail else 1,
                seconds=42 if detail else 6,
                attempts=[export(root, "retry", count=3), export(root, "final")] if detail else [],
            )
        )
    draft = dict(
        version=1,
        revisions=write(root / "revision", dict(version=1, projects=[])),
        projects=projects,
    )
    return draft, observations


def freeze_pages(root, capsys, draft):
    write(root / "draft", draft)
    dest = root / "frozen" / "input.json"
    # No independent revision pairs or other supplemental formats.
    assert intake_main(["--manifest", str(root / "draft"), "--freeze-to", str(dest)]) == 1
    return json.loads(capsys.readouterr().out)


@pytest.fixture
def trial(tmp_path, capsys):
    draft, observations = setup_pages(tmp_path)
    report = freeze_pages(tmp_path, capsys, draft)
    assert report["findings"] == []
    return dict(
        version=1,
        split="blind",
        reviewer="operator",
        manifest_sha256=report["frozen_sha256"],
        observations=observations,
    )


def score(root, capsys, trial, code, *extra):
    write(root / "run", trial)
    args = [
        "--manifest",
        str(root / "frozen/input.json"),
        "--expect-manifest-sha256",
        trial["manifest_sha256"],
        "--run",
        str(root / "run"),
        *extra,
    ]
    assert main(args) == code
    raw = capsys.readouterr().out
    for private in (
        "operator",
        "private comment",
        "detail.pdf",
        "model.dxf",
        trial["manifest_sha256"],
    ):
        assert private not in raw
    return json.loads(raw)


def test_manual_baseline_and_private_receipt(tmp_path, capsys, trial):
    receipt = str(tmp_path / "receipt")
    result = score(tmp_path, capsys, trial, 0, "--receipt", receipt)
    assert result["status"] == "measured" and result["intake_status"] == "incomplete"
    assert result["verified"] == result["correct_abstention"] == result["failed_fits"] == 1
    assert result["sheets"] == result["observed"] == result["attempts"] == 2
    assert result["recoveries"] == result["sheets_with_failed_fits"] == 1
    assert result["seconds"] == 48 and result["clicks"] == 12
    assert result["verified_median_seconds"] == 42 and result["verified_median_clicks"] == 11
    assert list(result["coverage"].values()) == [1] * 5
    first, second = result["projects"]
    row = first["rows"][0]
    assert row["rotation"] == 90 and row["cropped"] and row["controls"] == [3, 4]
    assert first["seconds"] == 42 and second["verified_median_seconds"] is None
    assert score(tmp_path, capsys, trial, 0, "--verify", receipt) == result
    score(tmp_path, capsys, trial, 2, "--receipt", receipt)
    trial["observations"].reverse()
    assert score(tmp_path, capsys, trial, 0) == result
    trial["observations"][0]["seconds"] += 1
    score(tmp_path, capsys, trial, 2, "--verify", receipt)


def test_consistent_fit_in_wrong_detail_and_missing_sheet(tmp_path, capsys, trial):
    trial["observations"][0]["attempts"] = [export(tmp_path, "wrong", offset=1000)]
    trial["observations"].pop()
    result = score(tmp_path, capsys, trial, 1)
    assert result["wrong_accept"] == result["missing"] == 1
    assert result["status"] == "failed" and result["verified_median_seconds"] is None
    assert result["failed_fits"] == 0
    trial["observations"].clear()
    empty = score(tmp_path, capsys, trial, 1)
    assert empty["missing"] == 2 and empty["status"] == "incomplete"


@pytest.mark.parametrize(
    "fault",
    [
        "duplicate",
        "reviewer",
        "other_split",
        "page",
        "slot",
        "source",
        "unit",
        "changed",
        "forged",
        "seconds",
        "clicks",
        "no_fit",
    ],
)
def test_reject_invalid_export_or_observation(tmp_path, capsys, trial, fault):
    obs = trial["observations"][0]
    if fault == "duplicate":
        trial["observations"].append(deepcopy(obs))
    elif fault == "reviewer":
        trial["reviewer"] = "a"
    elif fault == "other_split":
        trial["split"] = "tuning"
    elif fault in ("page", "slot"):
        obs[fault] += 1
    elif fault == "source":
        (tmp_path / "model.dxf").write_bytes(b"changed")
    elif fault == "changed":
        (tmp_path / "final").write_bytes(b"{}")
    elif fault in ("forged", "unit"):
        data = json.loads((tmp_path / "final").read_bytes())
        if fault == "unit":
            data["model_unit"] = "feet"
        else:
            data["model_corners"][2][1] += 1
        obs["attempts"][-1] = write(tmp_path / "final", data)
    elif fault == "no_fit":
        obs["attempts"].pop()
    else:
        obs[fault] = False
    assert score(tmp_path, capsys, trial, 2)["status"] == "invalid"


@pytest.mark.parametrize("fault", ["title_region", "unit", "scale_count", "slot", "model_corners"])
def test_conflicting_scan_label_cannot_freeze(tmp_path, capsys, fault):
    draft, _ = setup_pages(tmp_path)
    case = draft["projects"][0]["cases"][0]
    labels = json.loads((tmp_path / "detail.json").read_bytes())
    if fault == "unit":
        labels["unit"] = "inches"
    else:
        labels["scan"][fault] = {
            "title_region": [0, 0, 300, 300],
            "scale_count": 1,
            "slot": 99,
            "model_corners": None,
        }[fault]
    case["reconciled"] = write(tmp_path / "detail.json", labels)
    report = freeze_pages(tmp_path, capsys, draft)
    assert report["findings"] and "frozen_sha256" not in report


def test_archived_registration_replays():
    folder = Path(__file__).parents[1] / "fixtures/revision/footprint"
    raw = json.loads((folder / "manual-location-v2.json").read_bytes())
    checked = replay(folder / "piping-scan.pdf", folder / "piping.dxf", 1, 1, raw)
    assert checked.model_corners == ((430, 1480), (400, 1500), (420, 1530), (450, 1510))
    with pytest.raises(ValueError):
        replay(folder / "piping-scan.pdf", folder / "piping.dxf", 1, 2, raw)


def test_declined_and_failed_work_remains_in_effort(tmp_path, capsys, trial):
    trial["observations"][0].update(decision="abstain")
    trial["observations"][1].update(decision="failed")
    result = score(tmp_path, capsys, trial, 1)
    assert result["missed"] == result["failed"] == 1
    assert result["verified_median_seconds"] is None and result["seconds"] == 48
    assert result["recoveries"] == 0 and result["sheets_with_failed_fits"] == 1


def test_missing_scan_stratum_keeps_baseline_incomplete(tmp_path, capsys):
    draft, observations = setup_pages(tmp_path)
    draft["projects"].pop()
    report = freeze_pages(tmp_path, capsys, draft)
    trial = dict(
        version=1,
        split="blind",
        reviewer="operator",
        manifest_sha256=report["frozen_sha256"],
        observations=observations[:1],
    )
    result = score(tmp_path, capsys, trial, 1)
    assert result["coverage"]["unreadable"] == 0
    assert result["status"] == "incomplete" and result["verified"] == 1


def test_model_cannot_cross_the_blind_split(tmp_path, capsys):
    draft, _ = setup_pages(tmp_path)
    draft["projects"][1]["split"] = "tuning"
    report = freeze_pages(tmp_path, capsys, draft)
    assert len(report["findings"]) == 2
    assert "frozen_sha256" not in report


def test_legacy_copy_does_not_multiply_the_same_page(tmp_path, capsys):
    draft, _ = setup_pages(tmp_path)
    cases = draft["projects"][0]["cases"]
    copy = deepcopy(cases[0])
    copy.pop("model")
    labels = json.loads((tmp_path / "detail.json").read_bytes())
    labels.pop("scan")
    labels["inputs"].pop("model")
    labels["case"] = "legacy"
    copy.update(
        id="legacy",
        reviews=reviews(tmp_path, "legacy"),
        reconciled=write(tmp_path / "legacy.json", labels),
    )
    cases.append(copy)
    report = freeze_pages(tmp_path, capsys, draft)
    assert [row["issues"] for row in report["findings"]] == [["duplicate task"]] * 2
    assert "frozen_sha256" not in report
