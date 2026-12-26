"""The workstation trusts only a completed job and its private artifacts."""

import subprocess
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from web.backend import review_worker

from cad_dxf_agent.core.review_drawings import SheetRequest
from cad_dxf_agent.core.review_jobs import ReviewJob


@pytest.mark.parametrize("mode", ["timeout", "crash", "missing", "bad_receipt", "success"])
def test_never_interpret_console_text_as_a_report_or_refusal(monkeypatch, tmp_path, mode):
    job = ReviewJob(request=SheetRequest(before=tmp_path / "issued", after=tmp_path / "revised"))

    def child(command, **kwargs):
        assert kwargs["timeout"] == 180
        assert kwargs["stdout"] == kwargs["stderr"] == subprocess.DEVNULL
        assert ReviewJob.model_validate_json(kwargs["input"], strict=True) == job
        if mode == "timeout":
            raise subprocess.TimeoutExpired(command, 180)
        if mode == "bad_receipt":
            (tmp_path / "error.json").write_bytes(b"{}")
        if mode in ("crash", "success"):
            (tmp_path / "report.json").write_bytes(b'{"source":"worker"}')
        return SimpleNamespace(
            returncode={"crash": -9, "bad_receipt": 2}.get(mode, 0),
            stdout=b"noise",
            stderr=b"cad-analyze: unknown sheet in reviewed pair",
        )

    monkeypatch.setattr(review_worker.subprocess, "run", child)

    def run():
        review_worker.run_review(tmp_path, job, timeout=180, stopped="stopped", expired="expired")

    if mode == "success":
        run()
    else:
        with pytest.raises(HTTPException) as failure:
            run()
        assert failure.value.status_code == 503
        assert failure.value.detail == ("expired" if mode == "timeout" else "stopped")
