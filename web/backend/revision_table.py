"""Review the current DXF or a published comparison drawing and issue a separate copy."""

import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException, UploadFile
from pydantic import Field, TypeAdapter, model_validator

from cad_dxf_agent.core.document_store import DocumentStore
from cad_dxf_agent.core.issue_packet import issue_packet
from cad_dxf_agent.core.native_table import compare_native, select_native
from cad_dxf_agent.core.pdf_measure import parse_evidence_json
from cad_dxf_agent.core.plan_converter import drawing_digest
from cad_dxf_agent.core.review import MAX_EVIDENCE, ReviewError, ReviewRequest
from cad_dxf_agent.core.review_jobs import NativeRowRequest, ReviewJob, SetRowRequest
from cad_dxf_agent.core.revision_table import review_table
from cad_dxf_agent.models.comparison_schema import ApplyResult
from cad_dxf_agent.models.document_schema import UserDocument
from cad_dxf_agent.models.revision_table import (
    Digest,
    Inventory,
    Name,
    NativeTableV1,
    NativeTableWithGraphics,
    Preview,
    RevisionEntry,
    RowApproval,
    Selection,
    native_version,
)

from .drawing_sets import original_host
from .review_worker import run_review
from .revision_bundle import open_archive
from .session import Session
from .workstation_uploads import MAX_UPLOAD_SIZE, copy_upload
from .xrefs import _slot


class PublishedRun(ReviewRequest):
    run_id: str = Field(pattern=r"^[0-9a-f]{8}$")
    bundle_sha256: Digest


class TableSource(ReviewRequest):
    session_id: str = Field(min_length=1, max_length=128)
    run: PublishedRun | None = None


class NativeRowOptions(TableSource):
    layout: Name
    target: Name
    source_sha256: Digest
    entry: RevisionEntry | None = None
    approved: Digest | None = None


class NativeBaseline(ReviewRequest):
    layout: Name
    target: Name
    snapshot: str = Field(min_length=1, max_length=MAX_EVIDENCE)


class TableRequest(TableSource):
    baseline: NativeBaseline | None = None
    source_sha256: Digest | None = None
    selection: Selection | None = None

    @model_validator(mode="after")
    def bound_selection(self):
        if self.baseline and (self.selection or not self.source_sha256):
            raise ValueError("Choose one native table from the current inventory.")
        if self.selection and not self.source_sha256:
            raise ValueError("Open the sheet inventory before selecting a revision row.")
        return self


class IssueRequest(TableSource):
    preview_json: str = Field(min_length=1, max_length=MAX_EVIDENCE)
    approval: RowApproval


def _published(session: Session, run: PublishedRun, target: Path) -> dict:
    """Read the delivered member of the same sealed run, never the proposed revision."""
    if not session.bundle_dir or session.bundle_sha256 != run.bundle_sha256:
        raise HTTPException(409, "Revision run changed. Reopen the revision table.")
    try:
        current, stream = open_archive(
            session.bundle_dir, session.original_path, session.revision_path, run.bundle_sha256
        )
        with stream, ZipFile(stream) as archive:
            meta = json.loads(archive.read("run_metadata.json"))
            result = ApplyResult.model_validate_json(archive.read("apply_result.json"))
            outcome = "partial" if result.failure_count else "applied"
            name = f"master.{'partial' if result.failure_count else 'updated'}.{current}.dxf"
            if (
                current != run.run_id
                or current != result.run_id
                or not result.success_count
                or meta["apply_outcome"] != outcome
                or meta["success_count"] != result.success_count
                or meta["failure_count"] != result.failure_count
                or meta["output_drawing"]["filename"] != name
                or archive.getinfo(name).file_size > MAX_UPLOAD_SIZE
            ):
                raise ValueError("No matching published drawing")
            with archive.open(name) as original, target.open("xb") as copy:
                shutil.copyfileobj(original, copy)
            digest = drawing_digest(target)
            if digest != meta["output_drawing"]["sha256"]:
                raise ValueError("Published bytes changed")
    except (BadZipFile, KeyError, TypeError, ValueError, OSError) as exc:
        raise HTTPException(409, "Cannot verify this run's issued DXF. Check the bundle.") from exc
    return {
        **run.model_dump(),
        "outcome": outcome,
        "source_sha256": digest,
        "operations": [
            op.model_dump(mode="json", include={"op_id", "op_type", "success", "entity_handle"})
            for op in result.applied
        ],
    }


def _set_row(
    work: Path,
    session: Session,
    store: DocumentStore,
    doc: UserDocument,
    source: Path,
    body: TableRequest | IssueRequest,
    packet: Path | None,
    record: dict | None,
) -> dict | None:
    # Keep native archive parsing in a disposable worker. Only the session owner
    # can supply the original library package, never a path from the request.
    data = store.get_file_data(session.user_id, session.document_id)
    if not data:
        raise HTTPException(409, "Saved set unavailable. Reopen the drawing set.")
    if original_host(doc, data) != session.original_path.read_bytes():
        raise HTTPException(409, "The original host changed. Reopen the drawing set.")
    (work / "saved.zip").write_bytes(data)
    if record:
        (work / "revision-run.json").write_bytes(json.dumps(record, indent=2).encode())
    if isinstance(body, IssueRequest):
        (work / "preview.json").write_bytes(body.preview_json.encode())
        job = SetRowRequest(source=source, approval=body.approval)
    else:
        job = SetRowRequest(
            source=source, selection=body.selection, source_sha256=body.source_sha256
        )
    if not _slot.acquire(blocking=False):
        raise HTTPException(429, "A reference check is already running.")
    try:
        run_review(
            work,
            ReviewJob(request=job, packet=packet),
            timeout=180,
            stopped="Drawing set verification stopped.",
            expired="Drawing set verification timed out.",
        )
    finally:
        _slot.release()
    if packet is None:
        return json.loads((work / "report.json").read_bytes())
    return None


def process_table(
    session: Session,
    body: TableRequest | IssueRequest,
    packet: Path | None = None,
    store: DocumentStore | None = None,
) -> Inventory | Preview | dict | None:
    with TemporaryDirectory() as temp:
        source = session.working_path or session.original_path
        record = None
        if body.run:
            source = Path(temp) / "published.dxf"
            record = _published(session, body.run, source)
        try:
            if store and session.document_id and (isinstance(body, IssueRequest) or body.selection):
                doc = store.get_document(session.user_id, session.document_id)
                if doc and "drawing_set_sha256" in doc.metadata:
                    return _set_row(Path(temp), session, store, doc, source, body, packet, record)
            if isinstance(body, TableRequest):
                if body.baseline:
                    baseline = body.baseline
                    try:
                        earlier = TypeAdapter(
                            NativeTableV1 | NativeTableWithGraphics
                        ).validate_python(
                            parse_evidence_json(baseline.snapshot, "native table"), strict=True
                        )
                        report = review_table(
                            source,
                            expected=body.source_sha256,
                            native_version=native_version(earlier.version),
                        )
                        assert isinstance(report, Inventory)
                        current = select_native(report, baseline.layout, baseline.target)
                        return compare_native(earlier, current).model_dump(mode="json")
                    except ReviewError:
                        # Preserve the source-change conflict and review error mappings.
                        raise
                    except (ValueError, RecursionError) as exc:
                        raise HTTPException(
                            422,
                            "Choose a native snapshot with the same layout, handle and table size.",
                        ) from exc
                report = review_table(source, body.selection, body.source_sha256)
                if isinstance(report, Inventory) and record:
                    return {**report.model_dump(), "run": record}
                return report
            assert packet is not None
            issue_packet(
                source,
                body.preview_json.encode(),
                body.approval,
                packet,
                run_record=json.dumps(record, indent=2).encode() if record else None,
            )
            return None
        except ReviewError as exc:
            if exc.reason == "drawing_set":
                raise HTTPException(
                    409, "Incomplete or changed drawing set. Review the references again."
                ) from exc
            if exc.reason in {"changed", "sheet"}:
                raise HTTPException(
                    409, "Drawing or preview changed. Review the row again."
                ) from exc
            raise HTTPException(
                422, "Check the sheet, template, protected layers and field limits. No copy issued."
            ) from exc


def process_native_row(
    session: Session,
    options: NativeRowOptions,
    plan: UploadFile | None,
    returned: UploadFile | None,
    checked: UploadFile | None,
) -> bytes:
    if (
        (plan is None) != (options.entry is not None)
        or (returned is None) != (options.approved is None)
        or (returned and not plan)
        or (checked and not returned)
    ):
        raise HTTPException(
            422, "Supply a new entry, a saved plan, or a reviewed plan and returned DXF."
        )
    if returned and not (returned.filename or "").lower().endswith(".dxf"):
        raise HTTPException(422, "Choose a returned DXF.")
    with TemporaryDirectory(prefix="cad-native-row-") as temp:
        work = Path(temp)
        source = session.working_path or session.original_path
        if options.run:
            source = work / "published.dxf"
            _published(session, options.run, source)
        if drawing_digest(source) != options.source_sha256:
            raise HTTPException(409, "Drawing changed. Reopen the revision table.")
        for upload, name in (
            (plan, "plan.json"),
            (checked, "checked.json"),
            (returned, "returned.dxf"),
        ):
            if upload:
                copy_upload(
                    upload, work / name, MAX_UPLOAD_SIZE if upload is returned else MAX_EVIDENCE
                )
        request = NativeRowRequest(
            source=source,
            source_sha256=options.source_sha256,
            layout=options.layout,
            target=options.target,
            entry=options.entry,
            approved=options.approved,
        )
        if not _slot.acquire(blocking=False):
            raise HTTPException(429, "A drawing review is already running. Try again shortly.")
        try:
            run_review(
                work,
                ReviewJob(request=request),
                timeout=180,
                stopped="Native table check stopped.",
                expired="Native table check timed out.",
            )
        except ReviewError as exc:
            if exc.reason == "changed":
                raise HTTPException(409, "Drawing changed. Reopen the revision table.") from exc
            if exc.reason == "native_row":
                raise HTTPException(422, str(exc)) from exc
            raise HTTPException(
                422, "Check the native table, its display copies and saved files."
            ) from exc
        finally:
            _slot.release()
        return (work / "report.json").read_bytes()
