"""Run PDF/DXF review against the session original in an isolated native parser."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from fastapi import HTTPException, UploadFile
from fastapi.responses import Response

from cad_dxf_agent.cli.control_points import parse_control_points
from cad_dxf_agent.core.review_jobs import RedlineRequest, ReviewJob

from .review_worker import run_review
from .workstation_uploads import MAX_UPLOAD_SIZE, copy_upload

_slot = BoundedSemaphore(1)


def review_native_edit(
    pdf: Path,
    drawing: UploadFile,
    page: int | None,
    slot: int | None,
    handle: str | None,
    approved: UploadFile | None,
    *,
    locate: bool = False,
    registered_handle: str | None = None,
    controls: list[str] | None = None,
    registration: UploadFile | None = None,
) -> Response:
    if Path(drawing.filename or "").suffix.lower() != ".dxf":
        raise HTTPException(422, "Choose the original native DXF.")
    if registration is not None and controls:
        raise HTTPException(422, "Choose saved registration or individual point pairs.")
    if (controls or registration is not None) and (
        approved is not None or not (locate or registered_handle is not None)
    ):
        raise HTTPException(422, "Reviewer points require a location or a registered selection.")
    if controls and (len(controls) > 256 or any(len(c) > 256 for c in controls)):
        raise HTTPException(
            422, "Supply at most 256 coordinate pairs of up to 256 characters each."
        )
    if registered_handle is not None and (handle is not None or locate or approved is not None):
        raise HTTPException(422, "Choose one handle for a registered preview.")
    if locate and (approved is not None or handle is not None):
        raise HTTPException(422, "Location requires only the drawing, page and markup.")
    if approved is None and (page is None or slot is None):
        raise HTTPException(422, "Select a PDF page and markup.")
    if approved is not None and any(value is not None for value in (page, slot, handle)):
        raise HTTPException(422, "The approved preview supplies its own page, slot and handle.")
    if not _slot.acquire(blocking=False):
        raise HTTPException(429, "A redline review is running. Try again when it finishes.")
    try:
        with TemporaryDirectory() as directory:
            work = Path(directory)
            source = work / "issued.dxf"
            copy_upload(drawing, source, MAX_UPLOAD_SIZE)
            saved = preview = output = None
            if registration is not None:
                saved = work / "registration.json"
                copy_upload(registration, saved, MAX_UPLOAD_SIZE)
            if approved is not None:
                preview, output = work / "preview.json", work / "edited.dxf"
                copy_upload(approved, preview, MAX_UPLOAD_SIZE)
            request = RedlineRequest(
                pdf=pdf,
                drawing=source,
                locate=locate,
                page=page,
                slot=slot,
                handle=handle or None,
                registered_handle=registered_handle,
                controls=parse_control_points(controls),
                registration=saved,
                approve=preview,
                output=output,
            )
            run_review(
                work,
                ReviewJob(request=request),
                timeout=120,
                stopped="Redline review stopped before producing a result.",
                expired="Redline review timed out.",
            )
            if output is not None:
                return Response(output.read_bytes(), media_type="application/dxf")
            return Response((work / "report.json").read_bytes(), media_type="application/json")
    except ValueError:
        if registration is not None:
            raise HTTPException(
                422, "Choose a manual location JSON saved for this PDF, page and native DXF."
            ) from None
        detail = (
            "Reopen the preview using the same original PDF and DXF."
            if approved is not None
            else "Check the native DXF and selected PDF markup."
        )
        raise HTTPException(422, detail) from None
    finally:
        _slot.release()
