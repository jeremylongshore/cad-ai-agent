"""Bounded native review process. Use a fresh private directory for every call."""

import subprocess
import sys
from pathlib import Path

from fastapi import HTTPException

from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.core.review_jobs import MAX_JOB_BYTES, RedlineRequest, Refusal, ReviewJob
from cad_dxf_agent.core.review_pdf_change import PdfChangeRequest


def run_review(work: Path, job: ReviewJob, *, timeout: int, stopped: str, expired: str) -> None:
    payload = job.model_dump_json().encode()
    if len(payload) > MAX_JOB_BYTES:
        raise HTTPException(413, "Review request exceeds the worker limit.")
    try:
        result = subprocess.run(  # noqa: S603 — fixed interpreter, module and private directory
            [sys.executable, "-m", "cad_dxf_agent.cli.review_worker", str(work)],
            input=payload,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        if result.returncode == 2:
            refusal = Refusal.model_validate_json((work / "error.json").read_bytes(), strict=True)
            if refusal.reason == "unavailable":
                raise HTTPException(503, stopped)
            raise ReviewError(refusal.reason, refusal.detail)
        if result.returncode:
            raise HTTPException(503, stopped)
        request = job.request
        if isinstance(request, RedlineRequest) and request.output is not None:
            expected = [request.output]
        elif job.packet is not None:
            expected = [job.packet]
        else:
            expected = [work / "report.json"]
            if isinstance(request, PdfChangeRequest):
                expected.append(work / "change.csv")
        if any(not path.is_file() or not path.stat().st_size for path in expected):
            raise HTTPException(503, stopped)
    except subprocess.TimeoutExpired:
        raise HTTPException(503, expired) from None
    except ReviewError:
        raise
    except (OSError, ValueError):
        raise HTTPException(503, stopped) from None
