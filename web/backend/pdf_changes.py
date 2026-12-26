"""Verify both sides of a PDF takeoff comparison in a disposable native process."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from fastapi import HTTPException, UploadFile
from pydantic import BaseModel

from cad_dxf_agent.core.pdf_measure import Unit
from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.core.review_jobs import ReviewJob
from cad_dxf_agent.core.review_pdf_change import PdfChangeRequest

from .review_worker import run_review
from .workstation_uploads import copy_upload, save_source


class PdfChangeFiles(BaseModel):
    change_json: str
    csv: str


_slot = BoundedSemaphore(1)


def _comparison_error(error: ReviewError) -> str:
    if error.reason == "mixed":
        return "Choose two lengths or two areas for the same scope."
    if error.reason == "changed":
        return (
            "The saved change differs from the quantities verified against the original drawings."
        )
    if error.reason in ("before", "after"):
        return (
            f"Could not verify the {error.reason} trace. "
            "Check its PDF, measurement and calibration."
        )
    return (
        "Could not verify the PDF comparison. Check the evidence files and both original drawings."
    )


def compare_uploaded_quantities(
    before: UploadFile,
    after: UploadFile,
    before_calibration: UploadFile,
    after_calibration: UploadFile,
    before_measurement: UploadFile | None,
    after_measurement: UploadFile | None,
    saved_change: UploadFile | None,
    scope: str | None,
    unit: Unit | None,
    decimals: int | None,
    max_size: int,
    *,
    packet: Path | None = None,
    with_manifest: bool = False,
) -> PdfChangeFiles | None:
    if scope and "\x00" in scope:
        raise HTTPException(422, "Scope contains an invalid character.")
    if saved_change is not None:
        if any(
            v is not None for v in (before_measurement, after_measurement, scope, unit, decimals)
        ):
            raise HTTPException(
                422, "Reopen a saved change with the two original PDFs and their full calibrations."
            )
    elif (
        before_measurement is None
        or after_measurement is None
        or not scope
        or not scope.strip()
        or not unit
    ):
        raise HTTPException(422, "Choose both measurements, a scope and an output unit.")
    if not _slot.acquire(blocking=False):
        raise HTTPException(
            429, "A PDF quantity comparison is running. Try again when it finishes."
        )
    try:
        with TemporaryDirectory(prefix="cad-pdf-change-") as temp:
            root = Path(temp)
            old = save_source(before, root / "before", max_size, pdf_only=True)
            new = save_source(after, root / "after", max_size, pdf_only=True)
            old_scale, new_scale = root / "before-scale.json", root / "after-scale.json"
            copy_upload(before_calibration, old_scale, max_size)
            copy_upload(after_calibration, new_scale, max_size)
            saved = old_trace = new_trace = None
            if saved_change is not None:
                saved = root / "saved.json"
                copy_upload(saved_change, saved, max_size)
            else:
                assert before_measurement is not None and after_measurement is not None
                old_trace, new_trace = root / "before.json", root / "after.json"
                copy_upload(before_measurement, old_trace, max_size)
                copy_upload(after_measurement, new_trace, max_size)
            request = PdfChangeRequest(
                before_source=old,
                after_source=new,
                before_calibration=old_scale,
                after_calibration=new_scale,
                before=old_trace,
                after=new_trace,
                change=saved,
                scope=scope,
                unit=unit,
                decimals=decimals,
            )
            run_review(
                root,
                ReviewJob(request=request, packet=packet, with_manifest=with_manifest),
                timeout=180,
                stopped="PDF comparison stopped before producing a report.",
                expired="PDF comparison timed out. Try smaller source drawings.",
            )
            if packet is not None:
                return None
            return PdfChangeFiles(
                change_json=(root / "report.json").read_bytes().decode("utf-8"),
                csv=(root / "change.csv").read_bytes().decode("utf-8"),
            )
    except ReviewError as exc:
        raise HTTPException(422, _comparison_error(exc)) from None
    finally:
        _slot.release()
