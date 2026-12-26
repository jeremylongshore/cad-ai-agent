"""Persist one reviewed package per library record, with independent working edits."""

from __future__ import annotations

import hashlib
from contextlib import suppress
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException, UploadFile
from fastapi.responses import Response

from cad_dxf_agent.core.document_store import DocumentStore, StorageLimitError
from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.core.review_jobs import ReviewJob
from cad_dxf_agent.core.xref_delivery import DeliveryRequest
from cad_dxf_agent.core.xref_files import MAX_FILE, MAX_TOTAL
from cad_dxf_agent.core.xref_graph import XrefRequest
from cad_dxf_agent.models.document_schema import UserDocument
from cad_dxf_agent.models.xrefs import ReferenceReport

from .review_worker import run_review
from .workstation_uploads import copy_upload
from .xrefs import _pairs, _slot


def _check_bytes(doc: UserDocument, data: bytes) -> None:
    if hashlib.sha256(data).hexdigest() != doc.metadata.get("drawing_set_sha256"):
        raise HTTPException(409, "The saved drawing set changed. Check the original delivery.")


def original_host(doc: UserDocument, data: bytes) -> bytes:
    """A single-file consumer must never receive archive bytes or a foreign entity."""
    if "drawing_set_sha256" not in doc.metadata:
        return data
    _check_bytes(doc, data)
    # Invalid archives and missing metadata have the same conflict response as a hash mismatch.
    with suppress(BadZipFile, KeyError, ValueError), ZipFile(BytesIO(data)) as archive:
        host = archive.getinfo(doc.metadata["drawing_set_host"])
        if host.file_size <= MAX_FILE:
            raw = archive.read(host)
            if hashlib.sha256(raw).hexdigest() == doc.metadata["host_sha256"]:
                return raw
    raise HTTPException(409, "The stored host does not match the reviewed drawing set.")


def _run(work: Path, request: DeliveryRequest) -> tuple[bytes, bytes | None]:
    if not _slot.acquire(blocking=False):
        raise HTTPException(429, "A reference check is already running.")
    try:
        packet = work / "delivery.zip" if request.reviewed_sha256 else None
        run_review(
            work,
            ReviewJob(request=request, packet=packet),
            timeout=180,
            stopped="Drawing set verification stopped.",
            expired="Drawing set verification timed out.",
        )
        return (work / "report.json").read_bytes(), packet.read_bytes() if packet else None
    except ReviewError as exc:
        if exc.reason == "changed":
            raise HTTPException(409, "The set changed. Review it again before delivery.") from None
        if exc.reason == "drawing_set":
            raise HTTPException(409, str(exc)) from None
        if exc.reason == "limit":
            raise HTTPException(413, "Drawing set exceeds the size or placement limits.") from None
        raise HTTPException(422, "Check the host and resolve all links before delivery.") from None
    finally:
        _slot.release()


def save_set(
    store: DocumentStore, uid: str, archive: UploadFile, host: str, remaps: str, reviewed: str
) -> UserDocument:
    with TemporaryDirectory(prefix="cad-save-set-") as directory:
        work = Path(directory)
        if len(remaps) > 65536:
            raise HTTPException(413, "Too many mappings.")
        try:
            source = XrefRequest(
                archive=work / "source.zip",
                host=host,
                remaps=_pairs.validate_json(remaps, strict=True),
            )
            request = DeliveryRequest(source=source, reviewed_sha256=reviewed)
        except ValueError:
            raise HTTPException(422, "Check the reviewed paths and report digest.") from None
        copy_upload(archive, work / "source.zip", MAX_TOTAL)
        raw, package = _run(work, request)
        if not package:
            raise HTTPException(503, "No verified package was created.")
        report = ReferenceReport.model_validate_json(raw)
        metadata = {
            "drawing_set_sha256": hashlib.sha256(package).hexdigest(),
            "drawing_set_host": report.host,
            "host_sha256": report.drawings[0].sha256,
            "drawing_count": len(report.drawings),
        }
        try:
            return store.save_document(uid, Path(report.host).name, package, metadata)
        except StorageLimitError as exc:
            raise HTTPException(413, str(exc)) from None


def review_saved_set(
    store: DocumentStore, uid: str, doc_id: str, reviewed: str | None, use_original: bool
) -> Response:
    doc = store.get_document(uid, doc_id)
    if doc is None or "drawing_set_sha256" not in doc.metadata:
        raise HTTPException(404, "Saved drawing set not found.")
    data = store.get_file_data(uid, doc_id)
    if not data:
        raise HTTPException(503, "Saved drawing set is unavailable.")
    _check_bytes(doc, data)
    with TemporaryDirectory(prefix="cad-reopen-set-") as directory:
        work = Path(directory)
        archive = work / "saved.zip"
        archive.write_bytes(data)
        working = None
        if not use_original:
            progress, current = store.get_work_snapshot(uid, doc_id)
            if doc.has_work_progress and progress is None:
                raise HTTPException(409, "Saved progress changed or is unavailable. Retry review.")
            if progress and progress.has_working_dxf:
                if not current or progress.doc_id != doc_id or progress.user_id != uid:
                    raise HTTPException(409, "Saved host revision is unavailable.")
                working = work / "approved.dxf"
                working.write_bytes(current)
        raw, package = _run(
            work,
            DeliveryRequest(
                source=XrefRequest(archive=archive, host=doc.metadata["drawing_set_host"]),
                working=working,
                reviewed_sha256=reviewed,
            ),
        )
        if package is not None:
            return Response(package, media_type="application/zip")
        return Response(
            raw,
            media_type="application/json",
            headers={"X-Drawing-Revision": "working" if working else "original"},
        )
