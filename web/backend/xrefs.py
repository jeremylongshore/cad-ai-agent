"""Inspect a temporary drawing set in a separate native worker."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from fastapi import HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import TypeAdapter

from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.core.review_jobs import ReviewJob
from cad_dxf_agent.core.xref_files import MAX_TOTAL
from cad_dxf_agent.core.xref_geometry import GeometryRequest
from cad_dxf_agent.core.xref_graph import XrefRequest

from .review_worker import run_review
from .workstation_uploads import copy_upload

_slot = BoundedSemaphore(1)
_pairs = TypeAdapter(tuple[tuple[str, str], ...])


def inspect_set(
    archive: UploadFile,
    host: str,
    remaps: str,
    unloaded: str,
    geometry: bool,
    revision: UploadFile | None,
) -> Response:
    if len(remaps) + len(unloaded) > 65536:
        raise HTTPException(413, "Reference decisions exceed the input limit.")
    if not _slot.acquire(blocking=False):
        raise HTTPException(429, "A reference check is already running.")
    try:
        with TemporaryDirectory(prefix="cad-xrefs-") as directory:
            work = Path(directory)
            # Never use the client filename or accept a filesystem root over HTTP.
            request = XrefRequest(
                archive=work / "drawings.zip",
                host=host,
                remaps=_pairs.validate_json(remaps, strict=True),
                unloaded=_pairs.validate_json(unloaded, strict=True),
            )
            copy_upload(
                archive,
                work / "drawings.zip",
                MAX_TOTAL,
                "Choose a drawing ZIP of 100 MiB or smaller.",
            )
            revised = None
            if revision is not None:
                copy_upload(
                    revision,
                    work / "revision.zip",
                    MAX_TOTAL,
                    "Choose a revision ZIP of 100 MiB or smaller.",
                )
                revised = request.model_copy(update={"archive": work / "revision.zip"})
            job = ReviewJob(
                request=(
                    GeometryRequest(original=request, revision=revised)
                    if geometry or revised
                    else request
                )
            )
            run_review(
                work,
                job,
                timeout=180,
                stopped="Reference check stopped before producing a report.",
                expired="Reference check timed out. Try a smaller set.",
            )
            return Response((work / "report.json").read_bytes(), media_type="application/json")
    except ReviewError as exc:
        if exc.reason == "drawing_set":
            raise HTTPException(409, str(exc)) from None
        if exc.reason == "limit":
            raise HTTPException(413, "Drawing set exceeds the size or placement limits.") from None
        raise HTTPException(422, "Check the ZIP, host path and reference decisions.") from None
    except ValueError:
        raise HTTPException(422, "Supply a host path and valid reference pairs.") from None
    finally:
        _slot.release()
