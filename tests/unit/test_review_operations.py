"""Shared review results, refusals and limits against issued files."""

import json
from pathlib import Path

import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.cli.review_worker import main as worker
from cad_dxf_agent.core.review import MAX_EVIDENCE, ReviewError
from cad_dxf_agent.core.review_drawings import (
    SheetRequest,
    TakeoffRequest,
    compare_quantities,
    compare_sheets,
)
from cad_dxf_agent.core.review_jobs import MAX_JOB_BYTES, RedlineRequest, Refusal, ReviewJob
from cad_dxf_agent.core.review_pdf_change import PdfChangeRequest, verify_change
from cad_dxf_agent.llm.review_redline import review_redline

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures"
REVISION = FIXTURES / "revision"


def test_takeoff_cli_matches_typed_schedule(capsys):
    pair = REVISION / "table_names"
    request = TakeoffRequest(before=pair / "issued.dxf", after=pair / "revised.dxf", unit="ft")
    report = compare_quantities(request)
    assert (
        main(["compare-takeoff", str(request.before), str(request.after), "--unit", "ft", "--json"])
        == 0
    )
    assert json.loads(capsys.readouterr().out) == report.model_dump(mode="json")


def test_sheet_refusal_survives_worker_and_cli(tmp_path, capsys):
    source = REVISION / "clean/master.dxf"
    pair = ("layout:Model", "layout:Missing")
    request = SheetRequest(before=source, after=source, pairs=(pair,))
    with pytest.raises(ReviewError) as failure:
        compare_sheets(request)
    assert failure.value.reason == "sheet"
    assert main(["match-sheets", str(source), str(source), "--pair", *pair]) == 2
    assert str(failure.value) in capsys.readouterr().err
    assert worker(tmp_path, ReviewJob(request=request).model_dump_json().encode()) == 2
    refusal = Refusal.model_validate_json((tmp_path / "error.json").read_bytes())
    assert refusal == Refusal(reason="sheet", detail=str(failure.value))
    assert not (tmp_path / "report.json").exists()


@pytest.mark.parametrize(
    "payload,reason", [(b"{}", "invalid"), (b"x" * (MAX_JOB_BYTES + 1), "limit")]
)
def test_invalid_job_cannot_publish(tmp_path, payload, reason):
    assert worker(tmp_path, payload) == 2
    assert json.loads((tmp_path / "error.json").read_bytes()) == {"reason": reason, "detail": ""}
    assert not (tmp_path / "report.json").exists()


def test_redline_preview_and_replay_limits(capsys, tmp_path):
    seed = REVISION / "redline"
    pdf, drawing = seed / "comments.pdf", seed / "issued.dxf"
    request = RedlineRequest(pdf=pdf, drawing=drawing, page=2, slot=1)
    report = review_redline(request)
    assert main(["review-redline", str(pdf), str(drawing), "--page", "2", "--slot", "1"]) == 0
    assert json.loads(capsys.readouterr().out) == report.model_dump(mode="json")
    preview, output = tmp_path / "preview.json", tmp_path / "approved.dxf"
    preview.write_text(report.model_dump_json(), encoding="utf-8")
    with pytest.raises(ReviewError, match="no other selection"):
        review_redline(request.model_copy(update={"approve": preview, "output": output}))
    with preview.open("wb") as stream:
        stream.truncate(MAX_EVIDENCE + 1)
    with pytest.raises(ReviewError) as failure:
        review_redline(RedlineRequest(pdf=pdf, drawing=drawing, approve=preview, output=output))
    assert failure.value.reason == "limit"
    assert not output.exists()


def test_pdf_comparison_identifies_the_wrong_original_without_leaking_paths(tmp_path):
    seed = FIXTURES / "pdf_review"
    slab = ROOT / "src/cad_dxf_agent/examples/slab"
    request = PdfChangeRequest(
        before_source=slab / "slab.pdf",
        after_source=slab / "addendum.pdf",
        before_calibration=seed / "issued-calibration.json",
        after_calibration=seed / "calibration.json",
        before=seed / "issued-area.json",
        after=seed / "area.json",
        scope="Slab",
        unit="ft",
    )
    assert str(verify_change(request).delta) == "60.00"
    wrong = request.model_copy(update={"before_source": request.after_source})
    with pytest.raises(ReviewError) as failure:
        verify_change(wrong)
    assert failure.value.reason == "before"
    assert worker(tmp_path, ReviewJob(request=wrong).model_dump_json().encode()) == 2
    assert json.loads((tmp_path / "error.json").read_bytes()) == {"reason": "before", "detail": ""}
    assert not (tmp_path / "change.csv").exists()


def test_legacy_pdf_change_limits_apply_during_extraction(monkeypatch, tmp_path, capsys):
    from zipfile import ZipFile

    from cad_dxf_agent.cli import pdf_change

    monkeypatch.setattr(pdf_change, "MAX_EVIDENCE", 4)
    packet = tmp_path / "received.zip"
    with ZipFile(packet, "w") as delivery:
        delivery.writestr("change.json", b"12345")
    output = tmp_path / "change.csv"
    assert main(["review-pdf-change", str(packet), "--output", str(output)]) == 2
    assert "change.json exceeds the 4-byte limit" in capsys.readouterr().err
    assert not output.exists()


def test_cli_reopens_more_manual_controls_than_the_workstation(tmp_path, capsys):
    seed = REVISION / "footprint"
    saved = json.loads((seed / "manual-location-v2.json").read_bytes())
    for i in range(253):
        x, y = 40 + i % 20, 50 + i // 20
        saved["controls"].append(
            {"page_xy": [x, y], "model_xy": [450 - 3 * x + 2 * y, 1120 + 2 * x + 3 * y]}
        )
    registration = tmp_path / "location.json"
    registration.write_text(json.dumps(saved))
    command = [
        "locate-redline",
        str(seed / "piping-scan.pdf"),
        str(seed / "piping.dxf"),
        "--page",
        "1",
        "--slot",
        "1",
        "--registration",
        str(registration),
    ]
    assert main(command) == 0
    report = json.loads(capsys.readouterr().out)
    assert len(report["controls"]) == 257
    for point, expected in zip(report["model_corners"], saved["model_corners"], strict=True):
        assert point == pytest.approx(expected, abs=1e-10, rel=0)
    saved["controls"] *= 16
    registration.write_text(json.dumps(saved))
    assert main(command) == 2
    assert "4096 registration controls" in capsys.readouterr().err
