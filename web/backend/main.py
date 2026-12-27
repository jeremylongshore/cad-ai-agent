"""CAD DXF Agent — Web Backend (FastAPI).

Routes:
    GET  /api/health                  — Health check
    POST /api/sheet-matches           — Match two temporary PDF or DXF source sets
    POST /api/upload                  — Upload DXF/PDF, get session + file info
    POST /api/examples/office          — Open the packaged office plan in a temporary session
    POST /api/plan                    — Send prompt, get planned operations + preview
    POST /api/plan/cancel             — Stop one pending edit proposal
    POST /api/apply                   — Apply selected operations
    POST /api/compare                 — Upload revision DXF, compare against master
    GET  /api/dxf                     — Get raw DXF file (original/edited/comparison)
    GET  /api/render                  — Get PNG render (original/edited/diff/comparison)
    GET  /api/download                — Download edited DXF
    POST /api/revision/upload         — Upload revision DXF to existing session
    POST /api/revision/align          — Run alignment (auto or manual control points)
    POST /api/revision/diff           — Run comparison + generate revision ops
    POST /api/revision/approve        — Approve/reject individual revision ops
    POST /api/revision/apply          — Apply approved ops + export bundle
    GET  /api/revision/download       — Download bundle as zip

    # Document Library (EPIC-CAD-15)
    GET  /api/documents               — List user's document library
    POST /api/documents               — Upload DXF to library
    GET  /api/documents/usage         — Storage usage stats
    GET  /api/documents/{id}          — Get document metadata
    DELETE /api/documents/{id}        — Delete document
    POST /api/documents/{id}/load     — Load document into session (deduplicates)
    POST /api/documents/quantities    — Measure two original library DXFs
    POST /api/documents/quantities/csv — Download all rows verified against the library originals
    POST /api/documents/quantities/source-views — Inspect both original locations for a quantity row
    POST /api/documents/quantities/packet — Download a verified quantity review
    POST /api/quantity-packets/review — Verify or continue a received native DXF review ZIP
    POST /api/documents/compare       — Compare two library documents
    GET  /api/sessions/active         — List active sessions with document bindings
    POST /api/session/reconnect       — Reconnect to or recreate session for a document
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import shutil
import sys
from collections.abc import Awaitable, Callable
from contextlib import ExitStack, asynccontextmanager
from importlib.resources import files
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from threading import Event
from typing import TYPE_CHECKING, Annotated, Any, Literal
from uuid import UUID, uuid4

if TYPE_CHECKING:
    from cad_dxf_agent.core.document_store import DocumentStore
    from cad_dxf_agent.models.cad_schema import DrawingContext, EntityRef
    from cad_dxf_agent.models.document_schema import UserDocument
    from cad_dxf_agent.models.objective_schema import ObjectiveClassification
    from cad_dxf_agent.models.ops_schema import ChangeSet

from anyio import CapacityLimiter, to_thread
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field, FiniteFloat, ValidationError

# Add src/ to path so we can import the existing pipeline
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from cad_dxf_agent import __version__  # noqa: E402
from cad_dxf_agent.core.comparison.sheets import SheetComparison  # noqa: E402
from cad_dxf_agent.core.comparison_sources import (  # noqa: E402
    ComparisonSourceChangedError,
    source_hashes,
)
from cad_dxf_agent.core.document_store import DocumentListUnavailableError  # noqa: E402
from cad_dxf_agent.core.edit_history import EditHistory  # noqa: E402
from cad_dxf_agent.core.pdf_markups import PageMarkups, read_page_markups  # noqa: E402
from cad_dxf_agent.core.takeoff_comparison import SourceUnitConfirmation  # noqa: E402
from cad_dxf_agent.core.takeoff_review import QuantityReview, ReviewAction  # noqa: E402
from cad_dxf_agent.models.pdf_page import ReviewedLabel, SuggestedLabel  # noqa: E402
from cad_dxf_agent.models.xref_geometry import GeometryReport  # noqa: E402
from cad_dxf_agent.models.xrefs import ReferenceReport  # noqa: E402
from cad_dxf_agent.otel import span as otel_span  # noqa: E402
from cad_dxf_agent.settings import settings as cad_settings  # noqa: E402

from .api_v1 import router as v1_router  # noqa: E402
from .auth import (  # noqa: E402
    _get_profile,
    _get_tenant,
    _update_profile,
    get_licensed_user,
    is_dev_mode,
)
from .drawing_sets import original_host, review_saved_set, save_set  # noqa: E402
from .ifc import Action as IfcAction  # noqa: E402
from .ifc import coordinate  # noqa: E402
from .pdf_changes import PdfChangeFiles, compare_uploaded_quantities  # noqa: E402
from .pdf_workstation import (  # noqa: E402
    PdfAreaRequest,
    PdfCalibrationRequest,
    PdfLabelRequest,
    PdfLengthRequest,
    PdfReviewRequest,
    PdfTraceRequest,
    measure_source_area,
    measure_source_length,
    measure_source_path,
    render_page,
    review_calibration,
    review_source_label,
    reviewed_source_measurement,
)
from .quantity_packets import (
    QuantitySourceViews,
    packet_router,
    quantity_packet_response,
    quantity_source_views,
    quantity_spreadsheet,
)
from .revision_bundle import (  # noqa: E402
    RevisionApplyConflictError,
    apply_attempt,
    discard_bundle,
    open_archive,
    reset_review,
    seal_archive,
)
from .revision_table import (
    IssueRequest,
    NativeRowOptions,
    TableRequest,
    process_native_row,
    process_table,
)  # noqa: E402
from .session import Session, SessionManager  # noqa: E402
from .sheet_matching import compare_sources  # noqa: E402
from .workstation_uploads import MAX_UPLOAD_SIZE  # noqa: E402
from .xrefs import inspect_set  # noqa: E402

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
MAX_CONVERSATION_HISTORY = 10  # Max user+model entries kept per session
RENDER_ENTITY_LIMIT = 100_000  # Skip DXF preview render above this (OOM risk)

# ---------------------------------------------------------------------------
# Session manager (singleton)
# ---------------------------------------------------------------------------
session_mgr = SessionManager()


SESSION_CLEANUP_INTERVAL = 30 * 60  # 30 minutes


async def _session_cleanup_loop():
    """Periodically remove expired sessions to prevent memory/disk leaks.

    Before deleting, saves work progress for document-bound sessions
    so users can resume where they left off (EPIC-CAD-30).
    """
    while True:
        await asyncio.sleep(SESSION_CLEANUP_INTERVAL)
        try:
            # Save progress for expiring document-bound sessions before cleanup
            for session in list(session_mgr._sessions.values()):
                if session.document_id and session.conversation_history:
                    try:
                        await _save_work_progress(session, session.user_id)
                    except Exception:
                        logger.debug("Pre-cleanup save failed for %s", session.session_id)

            removed = session_mgr.cleanup_expired()
            if removed:
                logger.info("Session cleanup: removed %d expired session(s)", removed)
        except Exception:
            logger.exception("Session cleanup failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    dev_mode = is_dev_mode()
    otel_enabled = os.getenv("OTEL_ENABLED", "").strip() in ("1", "true", "yes")

    if dev_mode and otel_enabled:
        # Dev mode: use InMemorySpanExporter for trace capture via debug endpoints
        try:
            from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

            from cad_dxf_agent.otel import init_otel_testing

            _debug_exporter = InMemorySpanExporter()
            init_otel_testing(_debug_exporter)

            from .debug_routes import router as debug_router
            from .debug_routes import set_exporter

            set_exporter(_debug_exporter)
            app.include_router(debug_router)
            logger.info("OTel debug trace capture enabled (InMemorySpanExporter)")
        except ImportError:
            logger.warning("OTel packages not installed, debug traces unavailable")
            from cad_dxf_agent.otel import init_otel

            init_otel(service_name="cad-dxf-web")
    else:
        from cad_dxf_agent.otel import init_otel

        init_otel(service_name="cad-dxf-web")

    logger.info("CAD DXF Web Backend starting")

    # ezdxf uses one process-specific X display for ODA on Linux.
    app.state.dwg_capacity = CapacityLimiter(1)
    cleanup_task = asyncio.create_task(_session_cleanup_loop())
    yield
    cleanup_task.cancel()
    logger.info("CAD DXF Web Backend shutting down")


app = FastAPI(
    title="CAD DXF Agent Web API",
    version=__version__,
    lifespan=lifespan,
)


@app.exception_handler(DocumentListUnavailableError)
async def unavailable_document_list(request: Request, exc: DocumentListUnavailableError):
    logger.warning("Library listing failed on %s", request.url.path, exc_info=exc)
    return JSONResponse(
        status_code=503, content={"detail": "Could not read the document list. Please retry."}
    )


# Local clients and the explicitly configured frontend may access the API.
ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://localhost:5173",
]
custom_origin = os.getenv("CAD_WEB_CORS_ORIGIN")
if custom_origin:
    ALLOWED_ORIGINS.append(custom_origin)

# Register API v1 router (stateless agent endpoints)
app.include_router(v1_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-PDF-Frame", "X-PDF-Pages"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Log every request/response for debugging (method, path, status, duration)."""
    import time

    start = time.monotonic()
    response = await call_next(request)
    elapsed_ms = (time.monotonic() - start) * 1000

    if response.status_code >= 400:
        logger.warning(
            "%s %s → %d (%.0fms)",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
        )
    else:
        logger.info(
            "%s %s → %d (%.0fms)",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
        )
    return response


# ---------------------------------------------------------------------------
# Request / response schemas
# ---------------------------------------------------------------------------


class CancelPlanRequest(BaseModel):
    session_id: str
    planning_id: UUID


class PlanRequest(BaseModel):
    session_id: str
    prompt: str
    planning_id: UUID | None = None


class PromptRequest(PlanRequest):
    selected_regions: list[dict] | None = None
    client_metadata: dict | None = None


class ApplyRequest(BaseModel):
    session_id: str
    selected_ops: list[int] | None = None


class ClearHistoryRequest(BaseModel):
    session_id: str


class RevisionAlignRequest(BaseModel):
    session_id: str
    control_points: list[str] | None = None


class RevisionDiffRequest(BaseModel):
    session_id: str
    profile: str | None = None


class RevisionApproveItem(BaseModel):
    op_id: str
    action: Literal["approve", "reject"]


class RevisionApproveRequest(BaseModel):
    session_id: str
    approvals: list[RevisionApproveItem]
    review_token: str | None = None


class RevisionApplyRequest(BaseModel):
    session_id: str
    review_token: str | None = None


class V2PreviewRequest(BaseModel):
    session_id: str
    selected_ops: list[int] | None = None


class V2ApproveRequest(BaseModel):
    session_id: str
    plan_id: str
    approved: bool
    notes: str = ""


class V2ApplyRequest(BaseModel):
    session_id: str
    plan_id: str | None = None


class ReconnectRequest(BaseModel):
    document_id: str
    session_id: str | None = None


class LibraryPair(BaseModel):
    master_doc_id: str
    revision_doc_id: str


class CompareLibraryRequest(LibraryPair):
    profile: str | None = None


class LibraryQuantitiesRequest(LibraryPair):
    before_confirmation: SourceUnitConfirmation | None = None
    after_confirmation: SourceUnitConfirmation | None = None
    unit: Literal["mm", "cm", "m", "in", "ft", "yd"]


class LibraryReviewSource(LibraryQuantitiesRequest):
    schedule_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    review_json: str | None = None


class LibrarySourceViewsRequest(LibraryReviewSource):
    row_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class LibraryDecisionRequest(LibraryReviewSource):
    action: ReviewAction | None = None


# ---------------------------------------------------------------------------
# Dependency: get authenticated user
# ---------------------------------------------------------------------------


async def get_user(request: Request) -> dict:
    return await get_licensed_user(request)


app.include_router(packet_router, dependencies=[Depends(get_user)])


@app.post("/api/pdf/changes", response_model=PdfChangeFiles)
def pdf_quantity_changes(
    before: UploadFile = File(...),
    after: UploadFile = File(...),
    before_calibration: UploadFile = File(...),
    after_calibration: UploadFile = File(...),
    before_measurement: UploadFile | None = File(None),
    after_measurement: UploadFile | None = File(None),
    saved_change: UploadFile | None = File(None),
    scope: str | None = Form(None, max_length=4096),
    unit: Literal["in", "ft", "yd", "mm", "cm", "m"] | None = Form(None),
    decimals: int | None = Form(None, ge=0, le=6),
    user: dict = Depends(get_user),
):
    return compare_uploaded_quantities(
        before,
        after,
        before_calibration,
        after_calibration,
        before_measurement,
        after_measurement,
        saved_change,
        scope,
        unit,
        decimals,
        MAX_UPLOAD_SIZE,
    )


@app.post(
    "/api/pdf/changes/packet",
    response_class=FileResponse,
    responses={
        200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
def pdf_change_packet(
    with_manifest: bool = False,
    before: UploadFile = File(...),
    after: UploadFile = File(...),
    before_calibration: UploadFile = File(...),
    after_calibration: UploadFile = File(...),
    saved_change: UploadFile = File(...),
    user: dict = Depends(get_user),
):
    from starlette.background import BackgroundTask

    directory = TemporaryDirectory(prefix="cad-pdf-change-packet-")
    try:
        packet = Path(directory.name) / "pdf-change.zip"
        compare_uploaded_quantities(
            before,
            after,
            before_calibration,
            after_calibration,
            None,
            None,
            saved_change=saved_change,
            scope=None,
            unit=None,
            decimals=None,
            max_size=MAX_UPLOAD_SIZE,
            packet=packet,
            with_manifest=with_manifest,
        )
        return FileResponse(
            packet,
            media_type="application/zip",
            filename=packet.name,
            background=BackgroundTask(directory.cleanup),
        )
    except Exception:
        directory.cleanup()
        raise


async def _table_request(body: TableRequest | IssueRequest, uid: str, packet: Path | None = None):
    try:
        session = session_mgr.get(body.session_id, uid)
    except (KeyError, PermissionError) as exc:
        raise HTTPException(404, "Session unavailable") from exc
    async with session_mgr.session_lock(body.session_id):
        store = _get_document_store() if session.document_id else None
        return await to_thread.run_sync(process_table, session, body, packet, store)


@app.post("/api/revision-table")
async def review_revision_table(body: TableRequest, user: dict = Depends(get_user)):
    return await _table_request(body, user["uid"])


@app.post("/api/revision-table/native-row")
async def review_native_row(
    options: str = Form(..., max_length=16384),
    plan: UploadFile | None = File(None),
    returned: UploadFile | None = File(None),
    checked: UploadFile | None = File(None),
    user: dict = Depends(get_user),
) -> Response:
    """Return the exact CLI evidence bytes. Neither drawing enters edit history."""
    try:
        body = NativeRowOptions.model_validate_json(options, strict=True)
    except ValueError as exc:
        raise HTTPException(
            422, "Check the table, plain text fields, date and plan SHA-256."
        ) from exc
    try:
        session = session_mgr.get(body.session_id, user["uid"])
    except (KeyError, PermissionError) as exc:
        raise HTTPException(404, "Session unavailable") from exc
    async with session_mgr.session_lock(body.session_id):
        data = await to_thread.run_sync(process_native_row, session, body, plan, returned, checked)
    return Response(data, media_type="application/json")


@app.post("/api/revision-table/issue", response_class=FileResponse)
async def issue_revision_table(body: IssueRequest, user: dict = Depends(get_user)):
    """Issue a download without mutating working history or replacing an apply bundle."""
    from starlette.background import BackgroundTask

    directory = TemporaryDirectory(prefix="cad-sheet-issue-")
    try:
        packet = Path(directory.name) / "revision-issue.zip"
        await _table_request(body, user["uid"], packet)
        return FileResponse(
            packet,
            media_type="application/zip",
            filename=packet.name,
            background=BackgroundTask(directory.cleanup),
        )
    except BaseException:
        directory.cleanup()
        raise


@app.post("/api/ifc/{action}")
def ifc_review(
    action: IfcAction,
    reference: UploadFile = File(...),
    moving: UploadFile | None = File(None),
    saved: UploadFile | None = File(None),
    options: str | None = Form(None, max_length=16384),
    user: dict = Depends(get_user),
) -> Response:
    """Inspect an IFC model, review two files or replay a saved coordination report."""
    return coordinate(action, reference, moving, saved, options)


@app.post("/api/xrefs", response_model=ReferenceReport | GeometryReport)
def check_xrefs(
    archive: UploadFile = File(...),
    host: str = Form("", max_length=1024),
    remaps: str = Form("[]"),
    unloaded: str = Form("[]"),
    geometry: bool = Form(False),
    revision: UploadFile | None = File(None),
    user: dict = Depends(get_user),
) -> Response:
    """Check nested DXF references without opening or saving a library document."""
    return inspect_set(archive, host, remaps, unloaded, geometry, revision)


@app.post("/api/xrefs/save")
def save_drawing_set(
    archive: UploadFile = File(...),
    reviewed: str = Form(..., pattern=r"^[0-9a-f]{64}$"),
    host: str = Form("", max_length=1024),
    remaps: str = Form("[]"),
    user: dict = Depends(get_user),
) -> dict:
    """Persist exactly the reviewed host and its reachable sidecars."""
    doc = save_set(_get_document_store(), user["uid"], archive, host, remaps, reviewed)
    return {"document": doc.model_dump()}


@app.post("/api/documents/{doc_id}/drawing-set")
async def reopen_drawing_set(
    doc_id: str,
    reviewed: str | None = Form(None, pattern=r"^[0-9a-f]{64}$"),
    original: bool = Form(False),
    user: dict = Depends(get_user),
) -> Response:
    """Preview the stored set, or publish only the exact revision reviewed."""
    async with session_mgr.document_lock(user["uid"], doc_id):
        return await asyncio.to_thread(
            review_saved_set, _get_document_store(), user["uid"], doc_id, reviewed, original
        )


@app.post("/api/sheet-matches", response_model=SheetComparison)
def sheet_matches(
    before: UploadFile = File(...),
    after: UploadFile = File(...),
    pairs: str | None = Form(None),
    saved_report: UploadFile | None = File(None),
    before_labels: list[UploadFile] = File(default_factory=list),
    after_labels: list[UploadFile] = File(default_factory=list),
    user: dict = Depends(get_user),
) -> Response:
    return compare_sources(
        before, after, pairs, MAX_UPLOAD_SIZE, saved_report, before_labels, after_labels
    )


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _build_typed_compare_response(
    result: ComparisonResult,  # noqa: F821 — forward ref, imported at call site
    outputs: ComparisonOutputs,  # noqa: F821
    *,
    audit: AuditMetadata | None = None,  # noqa: F821
) -> dict:
    """Build a PlatformResponse dict for a comparison result.

    Shared between /api/compare and /api/v2/prompt compare handler.
    """
    from cad_dxf_agent.core.comparison.engine import ComparisonEngine
    from cad_dxf_agent.llm.response_builder import ResponseBuilder

    compare_data = ComparisonEngine.build_compare_response(result, outputs)
    compare_data["changelog"] = outputs.changelog.to_json()

    total = result.total_changes
    message = f"{total} change{'s' if total != 1 else ''} detected"
    resp = ResponseBuilder.comparison_result(
        message=message,
        data=compare_data,
        audit=audit,
    )
    return resp.model_dump()


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/api/health")
async def health():
    return {"status": "ok", "service": "cad-dxf-web"}


class EntitiesNearRequest(BaseModel):
    session_id: str
    x: FiniteFloat
    y: FiniteFloat
    radius: FiniteFloat = Field(default=50.0, ge=0)
    limit: int = Field(default=5, ge=0)
    space: str | None = None


def _entity_bounds(entity, stroke_bounds=None) -> dict:
    """Compute bounding box from entity geometry for frontend highlight overlay."""
    if (
        stroke_bounds is not None
        and entity.geometry
        and entity.geometry.kind.value
        in (
            "line",
            "polyline",
            "circle",
            "arc",
            "ellipse",
        )
    ):
        return {
            "minX": stroke_bounds.extmin.x,
            "minY": stroke_bounds.extmin.y,
            "maxX": stroke_bounds.extmax.x,
            "maxY": stroke_bounds.extmax.y,
        }
    ip = entity.world_insert_point
    x, y = (ip.x, ip.y) if ip else (0.0, 0.0)
    attrs = entity.attributes
    etype = entity.entity_type.value

    if etype == "LINE" and "end_point" in attrs:
        ex, ey = attrs["end_point"]
        return {
            "minX": min(x, ex),
            "minY": min(y, ey),
            "maxX": max(x, ex),
            "maxY": max(y, ey),
        }
    if etype == "LWPOLYLINE" and "vertices" in attrs:
        verts = attrs["vertices"]
        xs = [v[0] for v in verts]
        ys = [v[1] for v in verts]
        return {"minX": min(xs), "minY": min(ys), "maxX": max(xs), "maxY": max(ys)}
    if etype in ("CIRCLE", "ARC") and "radius" in attrs:
        r = attrs["radius"]
        return {"minX": x - r, "minY": y - r, "maxX": x + r, "maxY": y + r}
    if etype in ("TEXT", "MTEXT") and entity.text_geometry:
        from cad_dxf_agent.models.cad_schema import compute_approx_text_bbox

        bbox = compute_approx_text_bbox(
            entity.text_content or "",
            entity.text_geometry,
            mtext_width=attrs.get("mtext_width"),
        )
        if bbox:
            return {
                "minX": x + bbox[0].x,
                "minY": y + bbox[0].y,
                "maxX": x + bbox[1].x,
                "maxY": y + bbox[1].y,
            }
    # INSERT / fallback — pad around insert point
    pad = 20
    return {"minX": x - pad, "minY": y - pad, "maxX": x + pad, "maxY": y + pad}


def _entity_label(entity) -> str:
    """Human-readable label for an entity."""
    if entity.text_content:
        return f'{entity.entity_type.value}: "{entity.text_content[:40]}"'
    if entity.block_name:
        return f"INSERT: {entity.block_name}"
    return f"{entity.entity_type.value} on {entity.layer}"


def _op_bounds(op, context) -> dict | None:
    """Compute bounds for an operation's target entity."""
    if op.target_handle and context:
        for e in context.entities:
            if e.handle == op.target_handle:
                return _entity_bounds(e)
    # For add_* ops, derive from params
    params = op.params or {}
    pt = params.get("insert_point") or params.get("center") or params.get("start")
    if pt and isinstance(pt, dict):
        pad = params.get("radius", 20)  # default padding for reasonable visual buffer on focus
        return {
            "minX": pt["x"] - pad,
            "minY": pt["y"] - pad,
            "maxX": pt["x"] + pad,
            "maxY": pt["y"] + pad,
        }
    return None


@app.post("/api/entities/near")
async def entities_near(
    req: EntitiesNearRequest,
    user=Depends(get_user),
):
    """Find entities near a click point for viewer selection."""
    try:
        session = session_mgr.get(req.session_id, user["uid"])
    except (KeyError, PermissionError) as e:
        raise HTTPException(404, str(e)) from None

    if not session.context:
        raise HTTPException(400, "No drawing loaded")

    async with session_mgr.session_lock(req.session_id):
        context = session.context
        results = await asyncio.to_thread(_pick_entities, session, context, req)
        if session.context is not context:
            raise HTTPException(409, "Drawing changed during selection. Pick the entity again.")
        return results


def _pick_entities(session: Session, context: DrawingContext, req: EntitiesNearRequest):
    from cad_dxf_agent.core.drawing_picker import DrawingPicker

    picker = session.drawing_picker
    if picker is None or picker.entities is not context.entities:
        picker = session.drawing_picker = DrawingPicker(context.entities)
    hits = picker.near(req.x, req.y, req.radius, req.limit, req.space)

    return {
        "entities": [
            {
                "handle": e.handle,
                "entity_type": e.entity_type.value,
                "layer": e.layer,
                "space": e.space,
                "distance": distance,
                "insert_point": (
                    {"x": point.x, "y": point.y} if (point := e.world_insert_point) else None
                ),
                "label": _entity_label(e),
                "bounds": _entity_bounds(e, picker.bounds(e)),
            }
            for e, distance in hits
        ]
    }


class DrawingHealthRequest(BaseModel):
    session_id: str


@app.post("/api/drawing-health")
async def drawing_health_check(
    req: DrawingHealthRequest,
    user=Depends(get_licensed_user),
):
    """Run drawing health analysis on the uploaded DXF in a session.

    Returns a structured health report with score, issues, and evidence.
    """
    with otel_span("api.drawing_health") as span:
        try:
            session = session_mgr.get(req.session_id, user["uid"])
        except (KeyError, PermissionError) as e:
            raise HTTPException(404, str(e)) from None

        span.set_attribute("cad.session_id", req.session_id)

        dxf_path = session.original_path
        if dxf_path is None or not dxf_path.exists():
            raise HTTPException(400, "No DXF file in session")

        from cad_dxf_agent.core.dxf_reader import load_dxf
        from cad_dxf_agent.core.health_checker import check_drawing_health

        context = load_dxf(str(dxf_path))
        report = check_drawing_health(context)

        span.set_attribute("cad.health.score", report.score)
        span.set_attribute("cad.health.issues", len(report.issues))

        return {
            "score": report.score,
            "summary": report.summary,
            "issues": [issue.model_dump() for issue in report.issues],
            "checks_run": report.checks_run,
            "entity_count": report.entity_count,
            "layer_count": report.layer_count,
            "critical_count": report.critical_count,
            "warning_count": report.warning_count,
            "info_count": report.info_count,
        }


class DrawingComplianceRequest(BaseModel):
    session_id: str
    profile: str = "ibc-2021"


@app.post("/api/drawing-compliance")
async def drawing_compliance_check(
    req: DrawingComplianceRequest,
    user=Depends(get_licensed_user),
):
    """Run regulation-aware compliance validation on the uploaded DXF.

    Checks the drawing against a compliance profile (ada, ibc, residential)
    and returns a structured report with findings, code references, and score.
    """
    with otel_span("api.drawing_compliance") as span:
        try:
            session = session_mgr.get(req.session_id, user["uid"])
        except (KeyError, PermissionError):
            raise HTTPException(404, "Session not found or access denied") from None

        span.set_attribute("cad.session_id", req.session_id)
        span.set_attribute("cad.compliance.profile", req.profile)

        dxf_path = session.original_path
        if dxf_path is None or not dxf_path.exists():
            raise HTTPException(400, "No DXF file in session")

        from cad_dxf_agent.core.compliance_rules import check_compliance
        from cad_dxf_agent.core.dxf_reader import load_dxf
        from cad_dxf_agent.models.compliance_schema import BUILTIN_PROFILES

        if req.profile not in BUILTIN_PROFILES:
            raise HTTPException(
                422,
                f"Unknown profile: {req.profile}. Available: {', '.join(BUILTIN_PROFILES)}",
            )

        # Cache parsed DrawingContext on session for repeated compliance checks
        if session.context is None:
            session.context = load_dxf(str(dxf_path))
        context = session.context
        report = check_compliance(context, profile=req.profile)

        span.set_attribute("cad.compliance.score", report.score)
        span.set_attribute("cad.compliance.violations", report.violation_count)

        return {
            "profile": report.profile_name,
            "review_reason": report.review_reason,
            "passed": report.passed,
            "score": report.score,
            "findings": [f.model_dump() for f in report.findings],
            "checks_run": report.checks_run,
            "violation_count": report.violation_count,
            "warning_count": report.warning_count,
            "pass_count": report.pass_count,
            "zone_count": report.zone_count,
            "entity_count": report.entity_count,
        }


@app.get("/api/compliance-profiles")
async def list_compliance_profiles():
    """List available compliance profiles and their descriptions."""
    from cad_dxf_agent.models.compliance_schema import BUILTIN_PROFILES

    return {
        name: {
            "name": p.name,
            "description": p.description,
            "enabled_categories": [c.value for c in p.enabled_categories],
            "threshold_unit": p.threshold_unit,
        }
        for name, p in BUILTIN_PROFILES.items()
    }


@app.get("/api/profiles")
async def get_profiles():
    """List available comparison profiles (builtins only)."""
    from cad_dxf_agent.core.profiles import BUILTIN_PROFILES

    return {name: p.model_dump() for name, p in BUILTIN_PROFILES.items()}


# ---------------------------------------------------------------------------
# Document Library endpoints (EPIC-CAD-15)
# ---------------------------------------------------------------------------

# Local mode supports temporary memory or a persistent SQLite library.
_document_store = None


def _get_document_store():
    global _document_store
    if _document_store is None:
        from cad_dxf_agent.core.document_store import (
            GCSDocumentStore,
            InMemoryDocumentStore,
        )

        directory = os.getenv("CAD_LOCAL_LIBRARY_DIR")
        if is_dev_mode() and directory:
            from cad_dxf_agent.core.local_document_store import LocalDocumentStore

            _document_store = LocalDocumentStore(Path(directory))
            logger.info("Using persistent local document library")
        elif is_dev_mode():
            _document_store = InMemoryDocumentStore()
            logger.info("Using InMemory document store (dev mode)")
        else:
            bucket = os.getenv("CAD_DOCUMENT_BUCKET", "cad-dxf-agent-documents")
            _document_store = GCSDocumentStore(bucket_name=bucket)
            logger.info("Using GCS document store (bucket=%s)", bucket)
    return _document_store


# ---------------------------------------------------------------------------
# Work progress auto-save helper (EPIC-CAD-30)
# ---------------------------------------------------------------------------


async def _run_library_write(
    user_id: str, doc_id: str, write: Callable[[], Awaitable[bool]]
) -> bool:
    """Keep the document lock until the storage write and its session updates finish."""

    async def locked_write() -> bool:
        async with session_mgr.document_lock(user_id, doc_id):
            return await write()

    task = asyncio.create_task(locked_write())
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        # A disconnected client cannot stop a write already running in a worker thread.
        await asyncio.shield(task)
        raise


async def _save_work_progress(session: Session, user_id: str) -> bool:
    """Return whether the current library revision and progress were saved."""
    doc_id = session.document_id
    if not doc_id:
        return False

    async def save() -> bool:
        if session.document_id != doc_id:
            return False
        try:
            from cad_dxf_agent.models.work_progress_schema import WorkProgress

            progress = WorkProgress(
                user_id=user_id,
                doc_id=doc_id,
                tenant_id=getattr(session, "tenant_id", ""),
                conversation_history=session.conversation_history[-MAX_CONVERSATION_HISTORY:],
                edit_count=len(session.audit_events),
                last_prompt=next(
                    (
                        entry.get("text", entry.get("content", ""))
                        for entry in reversed(session.conversation_history)
                        if entry.get("role") == "user"
                    ),
                    "",
                ),
                has_working_dxf=session.edited_path is not None,
                audit_events=session.audit_events[-50:],  # Cap at 50 events
            )
            working_path = session.edited_path if progress.has_working_dxf else None
            store = _get_document_store()
            await asyncio.to_thread(
                store.save_work_progress, user_id, doc_id, progress, working_path
            )
            logger.debug("Auto-saved work progress for doc %s", session.document_id)
        except Exception as exc:
            # A storage failure must leave the current session and its download usable.
            logger.warning("Library save failed: %s", exc)
            return False
        return True

    return await _run_library_write(user_id, doc_id, save)


def _restore_work_progress(session: Session, user_id: str, store) -> bool:
    """Restore saved work progress into a session. Returns True if restored."""
    if not session.document_id:
        return False
    progress, working_data = store.get_work_snapshot(user_id, session.document_id)
    if progress is None:
        return False

    if progress.has_working_dxf and not working_data:
        raise HTTPException(
            status_code=503,
            detail="The saved working DXF is unavailable. Retry opening this document.",
        )

    session.conversation_history = progress.conversation_history
    session.audit_events = progress.audit_events

    # Restore working DXF if available
    if progress.has_working_dxf and working_data:
        working_path = session.session_dir / "working.dxf"
        working_path.write_bytes(working_data)
        session.working_path = working_path
        delivery = session.next_edit_path()
        delivery.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(working_path, delivery)
        session.edited_path = delivery

    return True


# ---------------------------------------------------------------------------
# Profile + Workspace endpoints (EPIC-CAD-30)
# ---------------------------------------------------------------------------


class ProfileUpdateRequest(BaseModel):
    display_name: str | None = None
    company: str | None = None


@app.get("/api/profile")
async def get_profile(user: dict = Depends(get_user)):
    """Get the current user's profile."""
    if is_dev_mode():
        return {
            "profile": {
                "uid": user["uid"],
                "email": user.get("email", "dev@localhost"),
                "display_name": user.get("display_name", "Dev User"),
                "company": "",
                "tenant_id": user.get("tenant_id", "dev-tenant"),
                "role": "owner",
            }
        }
    from starlette.concurrency import run_in_threadpool

    profile = await run_in_threadpool(_get_profile, user["uid"])
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    return {"profile": profile}


@app.put("/api/profile")
async def update_profile(body: ProfileUpdateRequest, user: dict = Depends(get_user)):
    """Update the current user's display name and/or company."""
    if is_dev_mode():
        profile = {"uid": user["uid"], "display_name": body.display_name or ""}
        if body.company is not None:
            profile["company"] = body.company
        return {"profile": profile}

    updates = {}
    if body.display_name is not None:
        updates["display_name"] = body.display_name
    if body.company is not None:
        updates["company"] = body.company
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")

    from starlette.concurrency import run_in_threadpool

    profile = await run_in_threadpool(_update_profile, user["uid"], updates)
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    return {"profile": profile}


@app.get("/api/workspace")
async def get_workspace(user: dict = Depends(get_user)):
    """Get the current user's workspace/tenant info."""
    tenant_id = user.get("tenant_id", "")
    if is_dev_mode():
        return {
            "workspace": {"tenant_id": "dev-tenant", "name": "Dev Workspace", "plan": "personal"}
        }

    if not tenant_id:
        raise HTTPException(status_code=404, detail="No workspace found")

    from starlette.concurrency import run_in_threadpool

    tenant = await run_in_threadpool(_get_tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    return {"workspace": tenant}


@app.post("/api/documents/{doc_id}/save-progress")
async def save_document_progress(doc_id: str, user: dict = Depends(get_user)):
    """Manually save work progress for a document's active session."""
    existing = session_mgr.find_by_document(user["uid"], doc_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="No active session for this document")

    if not await _save_work_progress(existing, user["uid"]):
        if existing.document_id != doc_id:
            raise HTTPException(status_code=404, detail="No active session for this document")
        raise HTTPException(
            status_code=503, detail="Library save failed. Your session is still open."
        )
    return {"status": "saved", "doc_id": doc_id}


@app.delete("/api/documents/{doc_id}/work-progress")
async def clear_document_progress(doc_id: str, user: dict = Depends(get_user)):
    """Clear saved work progress (start fresh next time)."""
    uid = user["uid"]

    async def clear_and_detach() -> bool:
        store = _get_document_store()
        cleared = await asyncio.to_thread(store.clear_work_progress, uid, doc_id)
        if cleared:
            session_mgr.detach_document(uid, doc_id)
        return cleared

    try:
        cleared = await _run_library_write(uid, doc_id, clear_and_detach)
    except Exception as exc:
        logger.warning("Library progress clear failed", exc_info=True)
        raise HTTPException(
            status_code=503, detail="Could not clear saved work. Please retry."
        ) from exc
    if not cleared:
        raise HTTPException(status_code=404, detail="No work progress to clear")
    return {"status": "cleared", "doc_id": doc_id}


@app.get("/api/documents")
async def list_documents(user: dict = Depends(get_user)):
    """List all documents in the user's library."""
    store = _get_document_store()
    docs = await asyncio.to_thread(store.list_documents, user["uid"])
    return {"documents": [d.model_dump() for d in docs]}


@app.post("/api/documents")
async def upload_document(
    file: UploadFile = File(...),
    user: dict = Depends(get_user),
):
    """Upload a DXF to the user's permanent document library."""
    from cad_dxf_agent.core.document_store import (
        MAX_DOCUMENTS_PER_USER,
        MAX_FILE_SIZE_BYTES,
        MAX_TOTAL_STORAGE_BYTES,
        StorageLimitError,
    )

    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided")

    suffix = Path(file.filename).suffix.lower()
    if suffix not in (".dxf",):
        raise HTTPException(status_code=400, detail="Only DXF files are supported")

    data = await file.read(MAX_FILE_SIZE_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")

    store = _get_document_store()
    try:
        doc = await asyncio.to_thread(store.save_document, user["uid"], file.filename, data)
    except StorageLimitError as e:
        docs = await asyncio.to_thread(store.list_documents, user["uid"])
        used_bytes = sum(d.file_size_bytes for d in docs)
        raise HTTPException(
            status_code=413,
            detail={
                "message": str(e),
                "used_bytes": used_bytes,
                "max_bytes": MAX_TOTAL_STORAGE_BYTES,
                "document_count": len(docs),
                "max_documents": MAX_DOCUMENTS_PER_USER,
                "max_file_size_bytes": MAX_FILE_SIZE_BYTES,
                "usage_percent": round(used_bytes / MAX_TOTAL_STORAGE_BYTES * 100, 2)
                if MAX_TOTAL_STORAGE_BYTES
                else 0.0,
            },
        ) from e

    return {"document": doc.model_dump()}


@app.get("/api/documents/usage")
async def get_storage_usage(user: dict = Depends(get_user)):
    """Return storage usage stats for the current user's document library."""
    from cad_dxf_agent.core.document_store import (
        MAX_DOCUMENTS_PER_USER,
        MAX_FILE_SIZE_BYTES,
        MAX_TOTAL_STORAGE_BYTES,
    )

    store = _get_document_store()
    docs = await asyncio.to_thread(store.list_documents, user["uid"])
    used_bytes = sum(d.file_size_bytes for d in docs)
    usage_percent = (used_bytes / MAX_TOTAL_STORAGE_BYTES * 100) if MAX_TOTAL_STORAGE_BYTES else 0.0

    return {
        "used_bytes": used_bytes,
        "max_bytes": MAX_TOTAL_STORAGE_BYTES,
        "document_count": len(docs),
        "max_documents": MAX_DOCUMENTS_PER_USER,
        "max_file_size_bytes": MAX_FILE_SIZE_BYTES,
        "usage_percent": round(usage_percent, 2),
    }


@app.get("/api/documents/{doc_id}")
async def get_document_info(doc_id: str, user: dict = Depends(get_user)):
    """Get metadata for a specific document."""
    store = _get_document_store()
    doc = store.get_document(user["uid"], doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"document": doc.model_dump()}


@app.delete("/api/documents/{doc_id}")
async def delete_document(doc_id: str, user: dict = Depends(get_user)):
    """Delete a document from the user's library."""
    try:
        store = _get_document_store()
        deleted = await asyncio.to_thread(store.delete_document, user["uid"], doc_id)
    except Exception as exc:
        logger.warning("Library document deletion could not be confirmed", exc_info=True)
        raise HTTPException(
            status_code=503, detail="Could not confirm the deletion. Refresh the library and retry."
        ) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"status": "deleted", "doc_id": doc_id}


def _drawing_file_info(filename: str | None, context: DrawingContext) -> dict[str, Any]:
    # DXF layer names are case-insensitive. Prefer the spelling in the layer table.
    names = {layer.name.casefold(): layer.name for layer in context.layers}
    for entity in context.entities:
        names.setdefault(entity.layer.casefold(), entity.layer)
    layers = sorted(names.values(), key=str.casefold)
    info = {
        "filename": filename,
        "entity_count": context.entity_count,
        "layers": layers,
        "layer_count": len(layers),
        "drawing_units": context.drawing_unit.name.lower(),
    }
    if context.metadata.get("pdf_import_scope"):
        info["pdf_import_scope"] = context.metadata["pdf_import_scope"]
    return info


def _open_library_session(doc_id: str, user: dict) -> tuple[Session, bool, bool]:
    """Return the usable session, whether reused, and whether saved work was restored."""
    from ezdxf import DXFError

    from cad_dxf_agent.core.dxf_reader import load_dxf

    uid = user["uid"]
    try:
        store = _get_document_store()
        doc = store.get_document(uid, doc_id)
        if doc is None:
            raise HTTPException(status_code=404, detail="Library document not found.")

        existing = session_mgr.find_by_document(uid, doc_id)
        if existing is not None:
            store.touch_document(uid, doc_id)
            return existing, True, False

        original = store.get_file_data(uid, doc_id)
        if original is None:
            raise HTTPException(
                status_code=503,
                detail="The original DXF is unavailable. Retry opening the document.",
            )

        with ExitStack() as rollback:
            session = session_mgr.create(uid)
            rollback.callback(session_mgr.delete, session.session_id)
            session.document_id = doc_id
            session.tenant_id = user.get("tenant_id", "")
            session.original_path.write_bytes(original_host(doc, original))
            restored = _restore_work_progress(session, uid, store)
            if doc.has_work_progress and not restored:
                raise HTTPException(
                    status_code=503,
                    detail="Saved work progress is unavailable. Retry opening this document.",
                )

            path = session.working_path or session.original_path
            try:
                ctx = load_dxf(path)
            except (DXFError, ValueError, OSError) as exc:
                if isinstance(exc, OSError) and exc.errno is not None:
                    raise
                source = "saved working" if session.working_path else "original"
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"The {source} DXF could not be read. "
                        "Check the drawing or restore a library backup."
                    ),
                ) from exc

            session.context = ctx
            session.file_info = _drawing_file_info(doc.filename, ctx)
            session.edit_history = EditHistory(path, max_snapshots=cad_settings.max_undo_snapshots)
            session_mgr.save_metadata(session)
            store.touch_document(uid, doc_id)
            rollback.pop_all()
        return session, False, restored
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Unable to open library document", exc_info=True)
        raise HTTPException(
            status_code=503, detail="The library could not open this drawing. Please retry."
        ) from exc


@app.post("/api/documents/{doc_id}/load")
async def load_document(doc_id: str, user: dict = Depends(get_user)):
    """Open the active library revision or reuse its existing session."""
    async with session_mgr.document_lock(user["uid"], doc_id):
        session, _, restored = _open_library_session(doc_id, user)
    return {
        "session_id": session.session_id,
        "file_info": session.file_info,
        "document_id": doc_id,
        "restored": restored,
        "has_edited": session.edited_path is not None,
    }


@app.get("/api/sessions/active")
async def list_active_sessions(user: dict = Depends(get_user)):
    """List all active sessions with their document bindings for the current user."""
    sessions = session_mgr.list_user_sessions(user["uid"])
    return {
        "sessions": [
            {
                "session_id": s.session_id,
                "document_id": s.document_id,
                "file_info": s.file_info,
                "created_at": s.created_at,
            }
            for s in sessions
        ]
    }


@app.post("/api/session/reconnect")
async def reconnect_session(body: ReconnectRequest, user: dict = Depends(get_user)):
    """Reuse the active library session or restore and verify the saved drawing."""
    async with session_mgr.document_lock(user["uid"], body.document_id):
        session, reused, restored = _open_library_session(body.document_id, user)
    return {
        "session_id": session.session_id,
        "file_info": session.file_info,
        "document_id": body.document_id,
        "reconnected": reused,
        **({} if reused else {"restored": restored}),
        "has_edited": session.edited_path is not None,
    }


def _library_original(
    store: DocumentStore, uid: str, doc_id: str, role: str
) -> tuple[UserDocument, bytes]:
    document = store.get_document(uid, doc_id)
    if document is None:
        raise HTTPException(status_code=404, detail=f"{role} document not found")
    data = store.get_file_data(uid, doc_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"{role} document file not found")
    return document, original_host(document, data)


def _stage_quantity_originals(body: LibraryQuantitiesRequest, uid: str, work: Path) -> list[str]:
    store = _get_document_store()
    names = []
    for role, doc_id, local in (
        ("Master", body.master_doc_id, "before.dxf"),
        ("Revision", body.revision_doc_id, "after.dxf"),
    ):
        doc, data = _library_original(store, uid, doc_id, role)
        if Path(doc.filename).suffix.lower() != ".dxf":
            raise HTTPException(422, f"{role} must be an original DXF for quantity measurement")
        (work / local).write_bytes(data)
        names.append(doc.filename)
    return names


def _library_quantity_review(
    body: LibraryQuantitiesRequest, uid: str, work: Path
) -> QuantityReview:
    from ezdxf.lldxf.const import DXFError

    from cad_dxf_agent.core.review_drawings import TakeoffRequest, compare_quantities

    names = _stage_quantity_originals(body, uid, work)
    try:
        schedule = compare_quantities(
            TakeoffRequest(
                before=work / "before.dxf",
                after=work / "after.dxf",
                unit=body.unit,
                before_confirmation=body.before_confirmation,
                after_confirmation=body.after_confirmation,
            )
        )
    except (ValueError, DXFError) as exc:
        raise HTTPException(422, str(exc)) from exc
    schedule.before.filename, schedule.after.filename = names
    return QuantityReview.from_schedule(schedule)


@app.post("/api/documents/quantities")
def library_quantities(
    body: LibraryQuantitiesRequest, user: dict = Depends(get_user)
) -> QuantityReview:
    """Measure two owned library originals in a common physical unit."""
    with TemporaryDirectory(prefix="cad-quantities-") as directory:
        return _library_quantity_review(body, user["uid"], Path(directory))


def _bound_library_review(body: LibraryReviewSource, uid: str, work: Path) -> QuantityReview:
    from cad_dxf_agent.core.takeoff_review import verified_source_drawings

    if body.review_json is None:
        fresh = _library_quantity_review(body, uid, work)
        if fresh.schedule_sha256 != body.schedule_sha256:
            raise HTTPException(409, "The quantity schedule changed. Measure the pair again.")
        return fresh
    try:
        saved = QuantityReview.model_validate_json(body.review_json)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_input=False)[0]["msg"]) from exc
    if saved.schedule_sha256 != body.schedule_sha256:
        raise HTTPException(409, "This review belongs to a different quantity schedule.")
    if saved.schedule.unit != body.unit:
        raise HTTPException(409, f"Measure the pair in {saved.schedule.unit} to open this review.")
    _stage_quantity_originals(body, uid, work)
    try:
        with verified_source_drawings(saved, work / "before.dxf", work / "after.dxf"):
            return saved
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/documents/quantities/review")
def review_library_quantities(
    body: LibraryDecisionRequest, user: dict = Depends(get_user)
) -> QuantityReview:
    """Reopen a portable review against the owned originals and optionally append one decision."""
    with TemporaryDirectory(prefix="cad-quantity-review-") as directory:
        review = _bound_library_review(body, user["uid"], Path(directory))
        if body.action is None:
            return review
        try:
            return review.record(body.action)
        except ValidationError as exc:
            raise HTTPException(422, exc.errors(include_input=False)[0]["msg"]) from exc


@app.post(
    "/api/documents/quantities/csv",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}},
)
def library_quantity_csv(body: LibraryReviewSource, user: dict = Depends(get_user)) -> Response:
    """Reproduce the entire reviewed spreadsheet against both owned library originals."""
    with TemporaryDirectory(prefix="cad-library-csv-") as directory:
        review = _bound_library_review(body, user["uid"], Path(directory))
        return quantity_spreadsheet(review)


@app.post("/api/documents/quantities/source-views")
def library_quantity_source_views(
    body: LibrarySourceViewsRequest, user: dict = Depends(get_user)
) -> QuantitySourceViews:
    """Locate one quantity row on the verified before and after model-space drawings."""
    with TemporaryDirectory(prefix="cad-quantity-views-") as directory:
        work = Path(directory)
        review = _bound_library_review(body, user["uid"], work)
        return quantity_source_views(review, body.row_id, work / "before.dxf", work / "after.dxf")


@app.post(
    "/api/documents/quantities/packet",
    response_class=FileResponse,
    responses={
        200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
def library_quantity_packet(
    body: LibraryReviewSource, with_manifest: bool = False, user: dict = Depends(get_user)
):
    """Export the displayed schedule and its verified original drawings for offline review."""
    with TemporaryDirectory(prefix="cad-library-originals-") as directory:
        work = Path(directory)
        review = _bound_library_review(body, user["uid"], work)
        return quantity_packet_response(
            review, work / "before.dxf", work / "after.dxf", with_manifest=with_manifest
        )


@app.post(
    "/api/documents/compare",
    responses={
        200: {"content": {"application/dxf": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
def compare_library_documents(
    body: CompareLibraryRequest,
    output: Literal["report", "overlay"] = "report",
    user: dict = Depends(get_user),
):
    """Compare the owned original DXFs and return their report or native overlay.

    The JSON report identifies both sources by document ID, filename and SHA-256.
    Request output=overlay with the same pair and profile for an annotated DXF.
    """
    store = _get_document_store()
    master_doc, master_data = _library_original(store, user["uid"], body.master_doc_id, "Master")
    revision_doc, revision_data = _library_original(
        store, user["uid"], body.revision_doc_id, "Revision"
    )

    from cad_dxf_agent.core.comparison.engine import ComparisonEngine
    from cad_dxf_agent.core.profiles import load_profile
    from cad_dxf_agent.models.comparison_schema import ComparisonConfig

    try:
        config = ComparisonConfig(profile=load_profile(body.profile) if body.profile else None)
    except (KeyError, ValueError):
        raise HTTPException(status_code=400, detail="Unknown comparison profile") from None

    try:
        with TemporaryDirectory(prefix="cad-library-compare-") as directory:
            work = Path(directory)
            master_path, revision_path = work / "master.dxf", work / "revision.dxf"
            master_path.write_bytes(master_data)
            revision_path.write_bytes(revision_data)
            engine = ComparisonEngine()
            result = engine.compare(master_path, revision_path, config)
            outputs = engine.generate_outputs(
                master_path, revision_path, result, work / "comparison"
            )

            if output == "overlay":
                if outputs.diff_overlay_path is None:
                    raise HTTPException(status_code=503, detail="Comparison overlay unavailable")
                return Response(
                    outputs.diff_overlay_path.read_bytes(),
                    media_type="application/dxf",
                    headers={
                        "Content-Disposition": 'attachment; filename="comparison-overlay.dxf"'
                    },
                )

            response = _build_typed_compare_response(result, outputs)
            response["data"]["profile"] = body.profile
            response["data"]["sources"] = {
                role: {
                    "doc_id": document.doc_id,
                    "filename": document.filename,
                    "sha256": hashlib.sha256(original).hexdigest(),
                }
                for role, document, original in (
                    ("master", master_doc, master_data),
                    ("revision", revision_doc, revision_data),
                )
            }
        store.touch_document(user["uid"], body.master_doc_id)
        store.touch_document(user["uid"], body.revision_doc_id)
        return response
    except HTTPException:
        raise
    except ComparisonSourceChangedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as e:
        logger.error("Library comparison failed: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Comparison failed") from None


@app.post("/api/upload")
async def upload(
    file: UploadFile = File(...),
    user: dict = Depends(get_user),
):
    """Upload a DXF or PDF file and start a session."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided")

    ext = Path(file.filename).suffix.lower()
    if ext not in (".dxf", ".pdf", ".dwg"):
        raise HTTPException(status_code=400, detail=f"Unsupported file type: {ext}")

    content = await file.read(MAX_UPLOAD_SIZE + 1)
    if len(content) > MAX_UPLOAD_SIZE:
        raise HTTPException(status_code=413, detail="File too large. Maximum is 25 MB.")
    if ext == ".dwg":
        return await to_thread.run_sync(
            _open_temporary_drawing,
            user["uid"],
            file.filename,
            content,
            limiter=app.state.dwg_capacity,
        )
    return _open_temporary_drawing(user["uid"], file.filename, content)


@app.post("/api/examples/office")
def open_office_example(user: dict = Depends(get_user)):
    """Start a regular drawing session using the office plan shipped with the CLI."""
    try:
        content = files("cad_dxf_agent").joinpath("examples", "office", "issued.dxf").read_bytes()
    except OSError as exc:
        logger.exception("Could not read packaged office plan")
        raise HTTPException(
            status_code=503, detail="The office example is unavailable. You can upload a drawing."
        ) from exc
    return _open_temporary_drawing(user["uid"], "office-issued.dxf", content)


def _open_temporary_drawing(user_id: str, filename: str, content: bytes):
    session = session_mgr.create(user_id=user_id)
    try:
        return _initialize_temporary_drawing(session, filename, content)
    except Exception:
        session_mgr.delete(session.session_id)
        raise


def _initialize_temporary_drawing(session: Session, filename: str, content: bytes):
    ext = Path(filename).suffix.lower()
    session_dir = session.original_path.parent
    upload_path = session_dir / f"upload{ext}"
    upload_path.write_bytes(content)

    # Convert if needed
    dxf_path = session.original_path
    pdf_classifications = None
    if ext == ".pdf":
        try:
            from cad_dxf_agent.core.converter import convert_to_dxf

            result = convert_to_dxf(upload_path)
            if not result.success:
                detail = _user_friendly_conversion_error(result.error, ext)
                raise HTTPException(status_code=422, detail=detail)
            shutil.copy2(str(result.output_path), str(dxf_path))
            # Store page classifications for response
            pdf_classifications = result.classifications
        except ImportError:
            raise HTTPException(
                status_code=500,
                detail="PDF conversion is temporarily unavailable. Please try a .dxf file.",
            ) from None
    elif ext == ".dwg":
        _convert_dwg_to_dxf(upload_path, output_dir=session_dir, dest_path=dxf_path)
    else:
        shutil.copy2(str(upload_path), str(dxf_path))

    # Also copy as working file
    session.working_path = session_dir / "working.dxf"
    shutil.copy2(str(dxf_path), str(session.working_path))

    # Initialize edit history for undo/redo (EPIC-CAD-27)
    try:
        session.edit_history = EditHistory(
            session.working_path, max_snapshots=cad_settings.max_undo_snapshots
        )
    except OSError as hist_err:
        logger.warning("Edit history init failed (non-fatal): %s", hist_err)

    # Load and analyze
    try:
        from cad_dxf_agent.core.dxf_reader import load_dxf

        context = load_dxf(dxf_path)
        session.context = context

        session.file_info = _drawing_file_info(filename, context)
    except Exception as e:
        logger.error("Failed to load DXF: %s", e)
        raise HTTPException(
            status_code=422,
            detail="Failed to read DXF file. It may be corrupted.",
        ) from None

    # Render original preview
    # For PDF uploads: render first page directly (fast, no entity limit concern)
    # For DXF uploads: use ezdxf renderer (skip if too many entities — OOM risk)
    if ext == ".pdf":
        try:
            preview_path = session_dir / "original.png"
            frame, count = render_page(upload_path, 1, preview_path)
            session.file_info.update(pdf_first_frame=frame.model_dump(), pdf_page_count=count)
            session.original_render = preview_path
        except Exception as e:
            logger.warning("PDF preview render failed (non-fatal): %s", e, exc_info=True)
    elif context.entity_count <= RENDER_ENTITY_LIMIT:
        try:
            from cad_dxf_agent.core.renderer import render_dxf_to_png

            render_result = render_dxf_to_png(dxf_path, session_dir / "original.png")
            if render_result.success:
                session.original_render = render_result.output_path
            else:
                logger.warning("Original render returned failure: %s", render_result.error)
        except Exception as e:
            logger.warning("Original render failed (non-fatal): %s", e, exc_info=True)
    else:
        logger.info(
            "Skipping render for large drawing (%d entities > %d limit)",
            context.entity_count,
            RENDER_ENTITY_LIMIT,
        )

    response: dict = {
        "session_id": session.session_id,
        "file_info": session.file_info,
    }
    if pdf_classifications:
        pages = [c.report() for c in pdf_classifications]
        session.file_info["page_classifications"] = pages
        response["page_classifications"] = pages
    return response


def _planning_error(exc: Exception) -> HTTPException:
    from cad_dxf_agent.llm.errors import (
        PlannerCostBudgetError,
        PlannerOutputBudgetError,
        PlannerRetryExhaustedError,
        PlannerTimeoutError,
        PlannerUsageError,
        PlannerWorkerStoppedError,
    )

    if isinstance(exc, PlannerTimeoutError):
        return HTTPException(
            status_code=504,
            detail=f"Planning exceeded the {exc.timeout_seconds}s budget. Try a smaller edit or "
            "ask the server operator to increase CAD_PLANNER_TIMEOUT.",
        )
    if isinstance(exc, PlannerUsageError):
        return HTTPException(status_code=502, detail=str(exc))
    if isinstance(exc, (PlannerOutputBudgetError, PlannerCostBudgetError)):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, PlannerWorkerStoppedError):
        return HTTPException(
            status_code=502,
            detail="The model provider stopped before returning an edit plan. "
            "Retry the edit or ask the server operator to check the provider.",
        )
    if isinstance(exc, PlannerRetryExhaustedError):
        return HTTPException(
            status_code=502,
            detail="The model could not produce an edit plan. Try rephrasing the request "
            "or ask the server operator to check the model endpoint.",
        )
    return HTTPException(status_code=500, detail="Planning failed")


@app.post("/api/plan/cancel")
async def cancel_plan(body: CancelPlanRequest, user: dict = Depends(get_user)):
    """Signal just this session's pending edit, without waiting on its mutation lock."""
    try:
        session = session_mgr.get(body.session_id, user["uid"])
    except (KeyError, PermissionError):
        raise HTTPException(404, "Session unavailable.") from None
    job = session.planning_jobs.get(body.planning_id)
    if job is None:
        return {"cancelled": False}
    task, stopped = job
    stopped.set()
    task.cancel()
    return {"cancelled": True}


@asynccontextmanager
async def _planning_lock(session: Session, planning_id: UUID | None):
    """Register before queuing. Never let an abandoned result reach session history."""
    if planning_id is None:
        async with session_mgr.session_lock(session.session_id):
            yield None
        return
    if planning_id in session.planning_jobs:
        raise HTTPException(409, "This planning request is already active.")
    task = asyncio.current_task()
    if task is None:
        raise RuntimeError("Missing planning task")
    stopped = Event()
    session.planning_jobs[planning_id] = (task, stopped)
    try:
        async with session_mgr.session_lock(session.session_id):
            yield stopped
    except asyncio.CancelledError:
        if not stopped.is_set():
            stopped.set()
            raise
        raise HTTPException(
            409,
            detail={
                "code": "planning_cancelled",
                "message": "Planning stopped. No changes were applied.",
            },
        ) from None
    finally:
        session.planning_jobs.pop(planning_id, None)


@app.post("/api/plan")
async def plan(body: PlanRequest, user: dict = Depends(get_user)):
    """Run the planner on a user prompt for an uploaded file."""
    try:
        session = session_mgr.get(body.session_id, user["uid"])
    except (KeyError, PermissionError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from None

    async with _planning_lock(session, body.planning_id) as stopped:
        return await _plan_legacy_edit(session, body.prompt, stopped)


async def _plan_legacy_edit(session: Session, prompt: str, stopped: Event | None):
    if session.context is None:
        raise HTTPException(status_code=400, detail="No file loaded in session")

    from cad_dxf_agent.llm.intent_router import explicit_refusal

    session.clear_pending_edits()
    refusal = explicit_refusal(prompt)
    if refusal:
        return {
            "operations": [],
            "summary": "No operations planned.",
            "message": refusal.refusal_message,
            "validation": {
                "blockers": [{"message": refusal.refusal_message}],
                "warnings": [],
                "is_valid": False,
            },
        }

    try:
        from cad_dxf_agent.core.semantic_model import build_planner_context
        from cad_dxf_agent.core.validators import validate_changeset
        from cad_dxf_agent.llm.planner import run_planner
        from cad_dxf_agent.models.config_schema import RuleConfig

        planner_context = build_planner_context(session.context)
        rule_config = RuleConfig(protected_layers=cad_settings.protected_layers)
        image_path = session.current_render if cad_settings.vision_enabled else None

        changeset = await asyncio.to_thread(
            run_planner,
            prompt=prompt,
            drawing_context=planner_context,
            image_path=image_path,
            context=session.context,
            rule_config=rule_config,
            conversation_history=list(session.conversation_history) or None,
            cancelled=stopped,
        )

        # Validate
        validation = validate_changeset(changeset, session.context, rule_config)

        # Build operation summaries
        operations = []
        for op in changeset.operations:
            operations.append(
                {
                    "op_type": op.op_type.value
                    if hasattr(op.op_type, "value")
                    else str(op.op_type),
                    "target_handle": op.target_handle,
                    "target_layer": op.target_layer,
                    "description": _describe_op(op),
                    "params": op.params,
                    "bounds": _op_bounds(op, session.context),
                }
            )

        # Build text summary
        summary_parts = []
        for op_info in operations:
            summary_parts.append(op_info["description"])
        summary = "; ".join(summary_parts) if summary_parts else "No operations planned."

        # Use LLM message if available and no operations were planned
        llm_message = getattr(changeset, "message", None)

        # Track conversation history for multi-turn context (cap at 10 entries)
        history_text = llm_message if llm_message else summary
        session.conversation_history.append({"role": "user", "text": prompt})
        session.conversation_history.append({"role": "model", "text": history_text})
        if len(session.conversation_history) > MAX_CONVERSATION_HISTORY:
            session.conversation_history = session.conversation_history[-MAX_CONVERSATION_HISTORY:]

        session.changeset = None if changeset.clarification_required else changeset
        usage = changeset.planner_trace.token_usage if changeset.planner_trace else None
        return {
            **({"token_usage": usage.model_dump()} if usage else {}),
            "operations": operations,
            "summary": summary,
            "message": llm_message,
            "validation": {
                "blockers": [{"message": b.message} for b in validation.blockers],
                "warnings": [{"message": w.message} for w in validation.warnings],
                "is_valid": len(validation.blockers) == 0,
            },
        }

    except Exception as e:
        logger.error("Plan failed: %s", e, exc_info=True)
        raise _planning_error(e) from None


@app.post("/api/v2/prompt")
async def v2_prompt(body: PromptRequest, user: dict = Depends(get_user)):
    """Route a user prompt through the intent router and dispatch to the right handler.

    Returns a typed PlatformResponse envelope for all request types.
    Non-edit requests never reach the LLM planner.
    """
    import time as _time

    from cad_dxf_agent.llm.capability_registry import CapabilityRegistry
    from cad_dxf_agent.llm.intent_router import IntentRouter
    from cad_dxf_agent.llm.objective_classifier import ObjectiveClassifier
    from cad_dxf_agent.llm.response_builder import ResponseBuilder
    from cad_dxf_agent.models.response_schema import AuditMetadata, TaskFamily

    with otel_span("cad.web.v2_prompt", {"cad.web.session_id": body.session_id}):
        total_start = _time.monotonic()

        # Validate session
        try:
            session = session_mgr.get(body.session_id, user["uid"])
        except (KeyError, PermissionError) as e:
            raise HTTPException(status_code=404, detail=str(e)) from None

        if session.context is None:
            raise HTTPException(status_code=400, detail="No file loaded in session")

        # Classify intent (TaskFamily routing — existing behavior)
        router = IntentRouter.from_settings()
        intent = router.classify(body.prompt)

        # Objective classification (two-axis: RequestClass + ObjectiveTag)
        # Pass DrawingContext so family detection runs on real drawing data
        objective_cls = ObjectiveClassifier()
        objective = objective_cls.classify_with_family(
            body.prompt,
            intent.family,
            context=session.context,
        )

        audit = AuditMetadata(
            router_time_ms=intent.router_time_ms,
            router_source=intent.source,
            router_confidence=intent.confidence,
        )

        # Helper to enrich response with objective metadata
        def _enrich(resp_dict: dict) -> dict:
            return _enrich_with_objective(resp_dict, objective)

        # Gate unimplemented families
        registry = CapabilityRegistry()
        if not registry.is_implemented(intent.family):
            audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000
            return _enrich(
                ResponseBuilder.unsupported_operation(
                    family=intent.family,
                    audit=audit,
                ).model_dump()
            )

        terminal = ResponseBuilder.routing_response(intent, audit)
        if terminal is not None:
            if intent.refusal_message:
                async with session_mgr.session_lock(body.session_id):
                    session.clear_pending_edits()
            terminal.audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000
            return _enrich(terminal.model_dump())

        # Handle Q&A — deterministic, no LLM
        if intent.family == TaskFamily.QNA:
            from cad_dxf_agent.core.qna_pipeline import QnaPipeline

            pipeline = QnaPipeline()
            region = _parse_selected_region(body.selected_regions)
            ctx_start = _time.monotonic()
            result = pipeline.answer(
                prompt=body.prompt,
                context=session.context,
                region=region,
            )
            audit.context_build_time_ms = (_time.monotonic() - ctx_start) * 1000
            audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000
            result.audit = audit
            return _enrich(result.model_dump())

        # Handle compare (requires revision file)
        if intent.family == TaskFamily.COMPARE:
            if session.revision_path is None or not session.revision_path.exists():
                audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000
                return _enrich(
                    ResponseBuilder.needs_clarification(
                        message="Upload a revision file first to compare drawings.",
                        family=TaskFamily.COMPARE,
                        audit=audit,
                    ).model_dump()
                )

            # Use cached comparison result if available, else run pipeline
            if session.comparison_result is not None and session.comparison_changelog is not None:
                from cad_dxf_agent.core.comparison.engine import ComparisonOutputs

                outputs = ComparisonOutputs(
                    result=session.comparison_result,
                    changelog=session.comparison_changelog,
                    diff_overlay_path=session.diff_overlay_path,
                    master_path=session.original_path or Path(),
                    revision_path=session.revision_path,
                )
                audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000
                return _enrich(
                    _build_typed_compare_response(session.comparison_result, outputs, audit=audit)
                )

            audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000
            return _enrich(
                ResponseBuilder.needs_clarification(
                    message="Use /api/compare for full comparison workflow.",
                    family=TaskFamily.COMPARE,
                    audit=audit,
                ).model_dump()
            )

        # Handle markup_interpretation — deterministic redline report, no LLM
        if intent.family == TaskFamily.MARKUP_INTERPRETATION:
            from cad_dxf_agent.core.construction_ops import MarkupRedlineGenerator

            ctx_start = _time.monotonic()
            result = MarkupRedlineGenerator().generate(session.context, body.prompt)
            audit.context_build_time_ms = (_time.monotonic() - ctx_start) * 1000
            audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000

            return _enrich(
                ResponseBuilder.markup_redline(
                    message=(
                        f"{result.total_clouds} revision cloud(s) found, "
                        f"{result.total_affected_entities} affected entity(ies)."
                    ),
                    data=result.model_dump(),
                    confidence=result.aggregate_confidence,
                    ambiguity_flags=result.ambiguity_flags,
                    audit=audit,
                ).model_dump()
            )

        # Handle repeated_condition — deterministic, no LLM
        if intent.family == TaskFamily.REPEATED_CONDITION:
            from cad_dxf_agent.core.repeated_condition import ConditionDetector

            exemplar_handles = (
                body.selected_regions[0].get("handles", []) if body.selected_regions else []
            )
            prompt_lower = body.prompt.lower()
            is_batch = not exemplar_handles and any(
                kw in prompt_lower
                for kw in (
                    "batch",
                    "all conditions",
                    "condition report",
                    "condition plan",
                    "find all patterns",
                )
            )

            if is_batch:
                from cad_dxf_agent.core.construction_ops import BatchConditionPlanner

                ctx_start = _time.monotonic()
                result = BatchConditionPlanner().plan(session.context, body.prompt)
                audit.context_build_time_ms = (_time.monotonic() - ctx_start) * 1000
                audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000

                return _enrich(
                    ResponseBuilder.repeated_condition(
                        message=(
                            f"{result.total_groups} condition group(s), "
                            f"{result.total_instances} total instance(s)."
                        ),
                        data=result.model_dump(),
                        confidence=result.aggregate_confidence,
                        ambiguity_flags=result.ambiguity_flags,
                        audit=audit,
                    ).model_dump()
                )

            if not exemplar_handles:
                audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000
                return _enrich(
                    ResponseBuilder.needs_clarification(
                        message=(
                            "Select entities to use as the exemplar for repeated-condition search."
                        ),
                        family=TaskFamily.REPEATED_CONDITION,
                        audit=audit,
                    ).model_dump()
                )

            ctx_start = _time.monotonic()
            detector = ConditionDetector(session.context)
            result = detector.find_repeated(exemplar_handles)
            audit.context_build_time_ms = (_time.monotonic() - ctx_start) * 1000
            audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000

            return _enrich(
                ResponseBuilder.repeated_condition(
                    message=result.summary,
                    data=result.model_dump(),
                    evidence=[ev.model_dump() for c in result.candidates for ev in c.evidence[:3]],
                    confidence=result.candidates[0].confidence if result.candidates else 0.0,
                    ambiguity_flags=result.ambiguity_flags,
                    audit=audit,
                ).model_dump()
            )

        # Handle design_assist — deterministic layout analysis, no LLM
        if intent.family == TaskFamily.DESIGN_ASSIST:
            from cad_dxf_agent.core.design_ops import LayoutRecommender, ScopeBuilder
            from cad_dxf_agent.core.region_context import RegionContextBuilder

            ctx_start = _time.monotonic()
            region = None
            parsed_region = _parse_selected_region(body.selected_regions)
            if parsed_region:
                region = RegionContextBuilder().build(session.context, parsed_region)

            prompt_lower = body.prompt.lower()

            # Field summary sub-dispatch
            is_field = any(
                kw in prompt_lower
                for kw in (
                    "field summary",
                    "field report",
                    "construction summary",
                    "site report",
                )
            )
            if is_field:
                from cad_dxf_agent.core.construction_ops import FieldSummaryBuilder

                result = FieldSummaryBuilder().build(
                    context=session.context,
                    prompt=body.prompt,
                    region=region,
                    comparison_result=session.comparison_result,
                    changeset=session.changeset,
                )
                data = result.model_dump()
                message = f"Field summary: {len(result.sections)} section(s) available."
                confidence = result.aggregate_confidence
                flags = result.ambiguity_flags

            # Grid summary sub-dispatch
            elif any(
                kw in prompt_lower
                for kw in (
                    "grid",
                    "bay",
                    "column grid",
                    "structural grid",
                )
            ):
                from cad_dxf_agent.core.construction_ops import GridAnalyzer

                result = GridAnalyzer().analyze(session.context, body.prompt, region)
                data = result.model_dump()
                message = (
                    f"{len(result.grid_lines)} grid line(s), "
                    f"{len(result.bays)} bay(s). {result.drawing_summary}"
                )
                confidence = result.aggregate_confidence
                flags = result.ambiguity_flags

            # Detect scope workflow
            elif any(
                kw in prompt_lower
                for kw in ("scope of work", "full report", "design summary", "scope summary")
            ):
                result = ScopeBuilder().build(
                    context=session.context,
                    prompt=body.prompt,
                    region=region,
                    comparison_result=session.comparison_result,
                    changeset=session.changeset,
                )
                data = result.model_dump()
                message = f"Scope summary: {len(result.sections)} section(s) available."
                confidence = result.aggregate_confidence
                flags = result.ambiguity_flags
            else:
                result = LayoutRecommender().recommend(
                    session.context,
                    body.prompt,
                    region,
                )
                data = result.model_dump()
                message = (
                    f"{result.total_recommendations} recommendation(s). {result.drawing_summary}"
                )
                confidence = result.aggregate_confidence
                flags = result.ambiguity_flags

            audit.context_build_time_ms = (_time.monotonic() - ctx_start) * 1000
            audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000

            return _enrich(
                ResponseBuilder.design_assist(
                    message=message,
                    data=data,
                    confidence=confidence,
                    ambiguity_flags=flags,
                    audit=audit,
                ).model_dump()
            )

        if intent.family == TaskFamily.SUMMARY:
            ctx_start = _time.monotonic()
            prompt = body.prompt.strip().lower().rstrip(".?!")
            asks_for_changes = re.search(
                r"\b(changes?|changed|revisions?|differences?|edits?|updates?|updated|"
                r"modifications?|addend(?:um|a)|comparison)\b",
                prompt,
            )
            has_revision = session.comparison_result is not None or session.changeset is not None
            bare_summary = prompt in {"summary", "summarize", "summarise"}
            if asks_for_changes or (has_revision and bare_summary):
                from cad_dxf_agent.core.design_ops import RevisionSummarizer

                revision = RevisionSummarizer().summarize(
                    comparison_result=session.comparison_result,
                    changeset=session.changeset,
                    context=session.context,
                )
                data = revision.model_dump()
                confidence = min((e.confidence for e in revision.key_changes), default=0.5)
                flags = revision.ambiguity_flags
            else:
                from cad_dxf_agent.core.drawing_summarizer import summarize_drawing

                data = summarize_drawing(session.context).model_dump()
                confidence = None
                flags = []

            audit.context_build_time_ms = (_time.monotonic() - ctx_start) * 1000
            audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000
            return _enrich(
                ResponseBuilder.summary_result(
                    message=data["headline"],
                    data=data,
                    confidence=confidence,
                    ambiguity_flags=flags,
                    audit=audit,
                ).model_dump()
            )

        # Handle takeoff_estimate — deterministic counting, no LLM
        if intent.family == TaskFamily.TAKEOFF_ESTIMATE:
            from cad_dxf_agent.core.design_ops import TakeoffGenerator

            ctx_start = _time.monotonic()
            try:
                region = _takeoff_region(body.selected_regions, session.context)
            except SelectionError as exc:
                audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000
                return _enrich(
                    ResponseBuilder.needs_clarification(
                        message=str(exc), family=TaskFamily.TAKEOFF_ESTIMATE, audit=audit
                    ).model_dump()
                )

            result = TakeoffGenerator().generate(
                session.context,
                body.prompt,
                region,
            )
            audit.context_build_time_ms = (_time.monotonic() - ctx_start) * 1000
            audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000

            _conf_labels = {
                "high": 0.95,
                "medium": 0.7,
                "low": 0.4,
                "estimate_only": 0.2,
            }
            return _enrich(
                ResponseBuilder.takeoff_result(
                    message=(
                        f"{result.total_items} takeoff item(s), "
                        f"{result.total_quantity_items} total quantity."
                        if result.total_quantity_items is not None
                        else " ".join(result.caveats)
                    ),
                    data=result.model_dump(),
                    confidence=_conf_labels.get(result.aggregate_confidence.value, 0.5),
                    ambiguity_flags=result.ambiguity_flags,
                    audit=audit,
                ).model_dump()
            )

        # Handle edit_plan — dispatch to existing planner
        if intent.family == TaskFamily.EDIT_PLAN:
            async with _planning_lock(session, body.planning_id) as stopped:
                try:
                    from cad_dxf_agent.core.semantic_model import build_planner_context
                    from cad_dxf_agent.core.validators import validate_changeset
                    from cad_dxf_agent.llm.planner import run_planner
                    from cad_dxf_agent.models.config_schema import RuleConfig

                    session.clear_pending_edits()
                    ctx_start = _time.monotonic()
                    targets = _resolve_selection(body.selected_regions, session.context, edit=True)
                    handles = [entity.handle for entity in targets]
                    planner_context = build_planner_context(
                        session.context, selected_entities=targets or None
                    )
                    if targets:
                        planner_context["selection_description"] = _augment_prompt_with_selection(
                            "", [{"handles": handles}], session.context
                        ).strip()
                    rule_config = RuleConfig(protected_layers=cad_settings.protected_layers)
                    audit.context_build_time_ms = (_time.monotonic() - ctx_start) * 1000
                    image_path = session.current_render if cad_settings.vision_enabled else None

                    llm_start = _time.monotonic()
                    changeset = await asyncio.to_thread(
                        run_planner,
                        prompt=body.prompt,
                        drawing_context=planner_context,
                        image_path=image_path,
                        context=session.context,
                        rule_config=rule_config,
                        conversation_history=list(session.conversation_history) or None,
                        cancelled=stopped,
                    )
                    if changeset.planner_trace:
                        audit.token_usage = changeset.planner_trace.token_usage
                    audit.llm_time_ms = (_time.monotonic() - llm_start) * 1000
                    if changeset.clarification_required:
                        audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000
                        return _enrich(
                            ResponseBuilder.needs_clarification(
                                message=changeset.message,
                                family=TaskFamily.EDIT_PLAN,
                                audit=audit,
                            ).model_dump()
                        )
                    if targets:
                        by_handle = {entity.handle: entity for entity in targets}
                        for op in changeset.operations:
                            if not op.target_handle:
                                continue
                            target = by_handle.get(op.target_handle.upper())
                            if target is None:
                                raise SelectionError(
                                    "The planner proposed editing an entity outside your "
                                    "selection. Select the intended entities and try again."
                                )
                            op.target_handle = target.handle
                            op.target_space = target.space
                    val_start = _time.monotonic()
                    precision_candidates = None
                    precision_action_details = None
                    try:
                        precision_candidates, precision_action_details = _enrich_with_precision(
                            changeset,
                            session.context,
                            rule_config,
                            body.client_metadata,
                        )
                    except (ValueError, KeyError, TypeError) as prec_err:
                        logger.warning("Precision enrichment failed: %s", prec_err)

                    from cad_dxf_agent.core.plan_converter import changeset_to_plan, drawing_digest

                    validation = validate_changeset(changeset, session.context, rule_config)
                    edit_plan = changeset_to_plan(
                        changeset,
                        validation,
                        request_id=getattr(body, "request_id", ""),
                        source_sha256=drawing_digest(session.working_path or session.original_path),
                    )
                    edit_plan.selected_entity_handles = handles
                    audit.validation_time_ms = (_time.monotonic() - val_start) * 1000

                    operations = []
                    for op in changeset.operations:
                        operations.append(
                            {
                                "op_type": op.op_type.value
                                if hasattr(op.op_type, "value")
                                else str(op.op_type),
                                "target_handle": op.target_handle,
                                "target_layer": op.target_layer,
                                "target_space": op.target_space,
                                "description": _describe_op(op),
                                "params": op.params,
                                "bounds": _op_bounds(op, session.context),
                            }
                        )

                    summary_parts = [o["description"] for o in operations]
                    summary = (
                        "; ".join(summary_parts) if summary_parts else "No operations planned."
                    )
                    llm_message = getattr(changeset, "message", None)

                    # Track conversation history
                    history_text = llm_message if llm_message else summary
                    session.conversation_history.append({"role": "user", "text": body.prompt})
                    session.conversation_history.append({"role": "model", "text": history_text})
                    if len(session.conversation_history) > MAX_CONVERSATION_HISTORY:
                        session.conversation_history = session.conversation_history[
                            -MAX_CONVERSATION_HISTORY:
                        ]

                    for action, item in zip(edit_plan.actions, operations, strict=True):
                        action.rationale = item["description"]
                    session.edit_plan = edit_plan
                    session.changeset = changeset

                    audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000

                    return _enrich(
                        ResponseBuilder.plan_only(
                            operations=operations,
                            message=llm_message or summary,
                            validation={
                                "blockers": [{"message": b.message} for b in validation.blockers],
                                "warnings": [{"message": w.message} for w in validation.warnings],
                                "is_valid": len(validation.blockers) == 0,
                            },
                            audit=audit,
                            ambiguity_candidates=precision_candidates,
                            precision_actions=precision_action_details,
                        ).model_dump()
                    )

                except SelectionError as exc:
                    audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000
                    return _enrich(
                        ResponseBuilder.needs_clarification(
                            message=str(exc),
                            family=TaskFamily.EDIT_PLAN,
                            audit=audit,
                        ).model_dump()
                    )

                except Exception as e:
                    logger.error("v2 plan failed: %s", e, exc_info=True)
                    raise _planning_error(e) from None

        # Catch-all for families that are "implemented" but not yet wired
        audit.total_request_time_ms = (_time.monotonic() - total_start) * 1000
        return _enrich(
            ResponseBuilder.unsupported_operation(
                family=intent.family,
                audit=audit,
            ).model_dump()
        )


# ---------------------------------------------------------------------------
# v2 Preview / Approve / Apply (EPIC-CAD-08)
# ---------------------------------------------------------------------------


@app.post("/api/v2/preview")
async def v2_preview(body: V2PreviewRequest, user: dict = Depends(get_user)):
    """Build a structured preview from the session's edit plan."""
    try:
        session = session_mgr.get(body.session_id, user["uid"])
    except (KeyError, PermissionError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from None

    async with session_mgr.session_lock(body.session_id):
        return await _preview_reviewed_edit(session, body, user["uid"])


async def _preview_reviewed_edit(session: Session, body: V2PreviewRequest, actor: str):
    if session.edit_plan is None:
        raise HTTPException(status_code=400, detail="No edit plan in session. Send a prompt first.")

    from cad_dxf_agent.core.preview_builder import EditPreviewBuilder
    from cad_dxf_agent.llm.response_builder import ResponseBuilder
    from cad_dxf_agent.models.apply_schema import AuditEvent
    from cad_dxf_agent.models.config_schema import RuleConfig
    from cad_dxf_agent.models.response_schema import AuditMetadata

    plan = session.edit_plan
    if body.selected_ops is not None and session.changeset is not None:
        from cad_dxf_agent.core.plan_converter import changeset_to_plan
        from cad_dxf_agent.core.validators import validate_changeset

        indices = sorted(set(body.selected_ops))
        proposed = session.changeset.operations
        if any(index < 0 or index >= len(proposed) for index in indices):
            raise HTTPException(status_code=422, detail="Selection includes an unknown operation.")
        if indices != session.edit_plan.operation_indices:
            selected = session.changeset.model_copy(
                update={"operations": [proposed[i] for i in indices]}
            )
            rules = RuleConfig(protected_layers=cad_settings.protected_layers)
            selected_plan = changeset_to_plan(
                selected,
                validate_changeset(selected, session.context, rules),
                request_id=session.edit_plan.request_id,
                source_sha256=session.edit_plan.source_sha256,
            )
            selected_plan.selected_entity_handles = session.edit_plan.selected_entity_handles
            selected_plan.operation_indices = indices
            for action, op in zip(selected_plan.actions, selected.operations, strict=True):
                action.rationale = _describe_op(op)
            plan = selected_plan

    builder = EditPreviewBuilder(
        session.context, RuleConfig(protected_layers=cad_settings.protected_layers)
    )
    preview = await asyncio.to_thread(
        builder.build, plan, source_path=session.working_path or session.original_path
    )
    if plan.plan_id != session.edit_plan.plan_id or preview.status == "blocked":
        session.edit_approval = None
    session.edit_plan = plan
    session.edit_preview = preview

    # Record audit event
    session.audit_events.append(
        AuditEvent(
            event_type="preview_generated",
            plan_id=session.edit_plan.plan_id,
            preview_id=preview.preview_id,
            actor=actor,
            details={"total_actions": preview.total_actions, "status": preview.status.value},
        ).model_dump()
    )

    audit = AuditMetadata()
    return ResponseBuilder.structured_preview(
        preview=preview,
        audit=audit,
    ).model_dump()


@app.post("/api/v2/approve")
async def v2_approve(body: V2ApproveRequest, user: dict = Depends(get_user)):
    """Record an approval or rejection decision for an edit plan."""
    try:
        session = session_mgr.get(body.session_id, user["uid"])
    except (KeyError, PermissionError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from None

    async with session_mgr.session_lock(body.session_id):
        return _record_edit_approval(session, body, user["uid"])


def _record_edit_approval(session: Session, body: V2ApproveRequest, actor: str):
    completed = session.completed_edit_response
    if completed and completed["data"]["plan_id"] == body.plan_id:
        decision = completed["data"]["approval"]
        if not (body.approved and decision and decision["notes"] == body.notes):
            raise HTTPException(409, "This reviewed plan has already been applied.")
        return {"plan_id": body.plan_id, "approved": True, "event_type": "approval_granted"}

    if session.edit_plan is None:
        raise HTTPException(status_code=400, detail="No edit plan in session.")

    if session.edit_plan.plan_id != body.plan_id:
        raise HTTPException(status_code=400, detail="Plan ID mismatch.")
    if body.approved and (
        session.edit_plan.is_blocked
        or (session.edit_preview and session.edit_preview.status == "blocked")
    ):
        raise HTTPException(
            status_code=409, detail="The plan is blocked. Review a revised selection."
        )

    from cad_dxf_agent.models.apply_schema import ApprovalDecision, AuditEvent

    previous = session.edit_approval
    event_type = "approval_granted" if body.approved else "approval_rejected"
    if (
        previous
        and previous.plan_id == body.plan_id
        and previous.approved_by == actor
        and previous.approved == body.approved
        and previous.notes == body.notes
    ):
        return {"plan_id": body.plan_id, "approved": body.approved, "event_type": event_type}

    decision = ApprovalDecision(
        plan_id=body.plan_id,
        approved=body.approved,
        approved_by=actor,
        notes=body.notes,
    )
    session.edit_approval = decision

    session.audit_events.append(
        AuditEvent(
            event_type=event_type,
            plan_id=body.plan_id,
            actor=actor,
            details={"approved": body.approved, "notes": body.notes},
        ).model_dump()
    )

    return {
        "plan_id": body.plan_id,
        "approved": body.approved,
        "event_type": event_type,
    }


def _activate_edited_drawing(session: Session, path: Path) -> None:
    """Read the finished revision before switching the planner and download together."""
    from cad_dxf_agent.core.dxf_reader import load_dxf
    from cad_dxf_agent.core.renderer import render_dxf_to_png
    from cad_dxf_agent.core.save_as import staged_save

    working = session.session_dir / "working.dxf"
    context = load_dxf(path)
    updated_info = _drawing_file_info(session.file_info.get("filename"), context)
    with staged_save(working, ".dxf", session.original_path, path) as staged:
        shutil.copyfile(path, staged)
    context.file_path = str(working)
    session.working_path = working
    session.edited_path = path
    session.context = context
    session.file_info = {**session.file_info, **updated_info}
    session.drawing_picker = None
    session.clear_pending_edits()
    session.edited_render = None
    try:
        rendered = render_dxf_to_png(path, session.session_dir / "edited.png")
        if rendered.success:
            session.edited_render = rendered.output_path
    except Exception as exc:
        logger.warning("Edited render failed (non-fatal): %s", exc)


@app.post("/api/v2/apply")
async def v2_apply(body: V2ApplyRequest, user: dict = Depends(get_user)):
    """Apply the approved edit plan to the DXF file."""
    try:
        session = session_mgr.get(body.session_id, user["uid"])
    except (KeyError, PermissionError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from None

    async with session_mgr.session_lock(body.session_id):
        return await _apply_reviewed_edit(session, body.plan_id, user["uid"])


async def _apply_reviewed_edit(session: Session, plan_id: str | None, actor: str):
    from cad_dxf_agent.core.plan_converter import drawing_digest

    completed = session.completed_edit_response
    if completed and plan_id == completed["data"]["plan_id"]:
        expected = completed["data"]["output_sha256"]
        try:
            matches = all(
                path is not None and drawing_digest(path) == expected
                for path in (session.working_path, session.edited_path)
            )
        except OSError:
            matches = False
        if not matches:
            raise HTTPException(409, "The applied drawing has changed. Review the current DXF.")
        return completed

    if session.edit_plan is None:
        raise HTTPException(status_code=400, detail="No edit plan in session.")

    if plan_id is not None and plan_id != session.edit_plan.plan_id:
        raise HTTPException(status_code=409, detail="The reviewed plan has been replaced.")

    if (
        session.edit_preview
        and session.edit_preview.status == "blocked"
        and not session.edit_plan.is_blocked
    ):
        raise HTTPException(status_code=409, detail=session.edit_preview.summary)

    if session.context is None:
        raise HTTPException(status_code=400, detail="No drawing context in session.")

    from cad_dxf_agent.core.apply_pipeline import ApplyPipeline
    from cad_dxf_agent.llm.response_builder import ResponseBuilder
    from cad_dxf_agent.models.apply_schema import AuditEvent
    from cad_dxf_agent.models.config_schema import RevisionNoteConfig, RuleConfig
    from cad_dxf_agent.models.response_schema import AuditMetadata

    plan = session.edit_plan
    approval = session.edit_approval
    output_path = session.next_edit_path()

    pipeline = ApplyPipeline(
        session.context, RuleConfig(protected_layers=cad_settings.protected_layers)
    )
    result = pipeline.apply(
        plan=plan,
        dxf_path=session.working_path or session.original_path,
        output_path=output_path,
        approval=approval,
        revision_config=RevisionNoteConfig(enabled=True),
    )

    if session.edit_preview is not None:
        result.preview_id = session.edit_preview.preview_id
    label = plan.prompt or "edit"
    output_sha256 = None
    if result.output_path:
        try:
            output_sha256 = drawing_digest(output_path)
            _activate_edited_drawing(session, output_path)
        except Exception as exc:
            from cad_dxf_agent.models.apply_schema import ApplyStatus

            logger.error("Failed to reopen edited DXF: %s", exc)
            result.output_path = None
            result.status = ApplyStatus.FAILED
            result.summary = "The edited drawing could not be reopened."

    # Push edit snapshot for undo/redo (EPIC-CAD-27)
    if result.output_path and session.edit_history is not None:
        try:
            import ezdxf

            doc = ezdxf.readfile(str(result.output_path))
            session.edit_history.push(doc, label=label)
        except Exception as hist_err:
            logger.warning("Edit history push failed (non-fatal): %s", hist_err)

    # Record audit event
    session.audit_events.append(
        AuditEvent(
            event_type="apply_executed",
            plan_id=result.plan_id,
            apply_id=result.apply_id,
            actor=actor,
            details={
                "status": result.status.value,
                "success_count": result.success_count,
                "failure_count": result.failure_count,
            },
        ).model_dump()
    )

    audit = AuditMetadata()

    response = ResponseBuilder.structured_apply_result(result=result, audit=audit)
    if result.output_path:
        response.data["file_info"] = session.file_info
        response.data.update(
            source_sha256=plan.source_sha256,
            output_sha256=output_sha256,
            request_id=result.request_id,
            approval=approval.model_dump() if approval else None,
        )
    receipt = response.model_dump()
    if result.output_path:
        # Publish before the first await after activating the DXF. A lost client
        # can retry with its plan ID even if the library write gets interrupted.
        session.completed_edit_response = receipt
    if session.document_id:
        warnings = receipt["data"]["warnings"]
        warnings.append("Library save could not be confirmed. Download the edited DXF.")
        if await _save_work_progress(session, actor):
            warnings.pop()
        else:
            warnings[-1] = session.library_warning or (
                "Library save failed. Download the edited DXF before closing this session."
            )
    elif result.output_path and session.library_warning:
        receipt["data"]["warnings"].append(session.library_warning)
    return receipt


@app.post("/api/apply")
async def apply_changes(body: ApplyRequest, user: dict = Depends(get_user)):
    """Apply (selected) operations from the last plan."""
    async with session_mgr.session_lock(body.session_id):
        try:
            session = session_mgr.get(body.session_id, user["uid"])
        except (KeyError, PermissionError) as e:
            raise HTTPException(status_code=404, detail=str(e)) from None

        if session.changeset is None:
            raise HTTPException(status_code=400, detail="No plan to apply. Run /api/plan first.")

        try:
            from cad_dxf_agent.core.dxf_reader import load_dxf
            from cad_dxf_agent.core.edit_engine import EditEngine
            from cad_dxf_agent.core.save_as import staged_save
            from cad_dxf_agent.core.validators import validate_changeset
            from cad_dxf_agent.models.config_schema import RuleConfig
            from cad_dxf_agent.models.ops_schema import ChangeSet

            changeset = session.changeset

            # Filter to selected ops if specified
            if body.selected_ops is not None:
                selected = [
                    changeset.operations[i]
                    for i in sorted(set(body.selected_ops))
                    if 0 <= i < len(changeset.operations)
                ]
                changeset = ChangeSet(
                    operations=selected,
                    prompt=changeset.prompt,
                )

            if not changeset.operations:
                return {
                    "message": "Applied 0/0 operations.",
                    "render_available": bool(
                        session.edited_render and session.edited_render.exists()
                    ),
                    "results": [],
                }

            source = session.working_path or session.original_path
            context = load_dxf(source)
            rules = RuleConfig(protected_layers=cad_settings.protected_layers)
            validation = validate_changeset(changeset, context, rules)
            if validation.blockers:
                raise HTTPException(
                    status_code=422, detail="; ".join(b.message for b in validation.blockers)
                )

            engine = EditEngine(source, rules)
            results = engine.apply_changeset(changeset)
            if any(not result.success for result in results):
                raise HTTPException(
                    status_code=422,
                    detail=next(
                        (
                            r.description
                            for r in results
                            if not r.success and r.description.startswith("Dimension ")
                        ),
                        "Selected edits could not all be applied.",
                    ),
                )

            delivery = session.next_edit_path()
            with staged_save(
                delivery, ".dxf", session.original_path, session.working_path
            ) as staged:
                engine.save(staged)
            _activate_edited_drawing(session, delivery)

            # Push edit snapshot for undo/redo (EPIC-CAD-27)
            if session.edit_history is not None:
                try:
                    label = changeset.prompt or "edit"
                    session.edit_history.push(engine.doc, label=label)
                except Exception as hist_err:
                    logger.warning("Edit history push failed (non-fatal): %s", hist_err)

            render_available = session.edited_render is not None and session.edited_render.exists()
            success_count = sum(1 for r in results if r.success)

            library_saved = (
                await _save_work_progress(session, user["uid"]) if session.document_id else None
            )

            return {
                "message": f"Applied {success_count}/{len(results)} operations.",
                "dimension_updates": [u.model_dump(mode="json") for u in engine.dimension_updates],
                "library_saved": library_saved,
                "library_warning": session.library_warning,
                "render_available": render_available,
                "file_info": session.file_info,
                "results": [
                    {
                        "success": r.success,
                        "message": r.description,
                    }
                    for r in results
                ],
            }

        except HTTPException:
            raise
        except Exception as e:
            logger.error("Apply failed: %s", e, exc_info=True)
            raise HTTPException(
                status_code=500,
                detail="Apply failed",
            ) from None


@app.post("/api/clear-history")
async def clear_history(body: ClearHistoryRequest, user: dict = Depends(get_user)):
    """Clear conversation history for a session (keep the file loaded)."""
    try:
        session = session_mgr.get(body.session_id, user["uid"])
    except (KeyError, PermissionError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from None

    async with session_mgr.session_lock(body.session_id):
        session.conversation_history = []
        session.clear_pending_edits()
    return {"message": "Conversation cleared."}


# ---------------------------------------------------------------------------
# Edit History endpoints — undo/redo/snapshot (EPIC-CAD-27)
# ---------------------------------------------------------------------------


class UndoRedoRequest(BaseModel):
    session_id: str


class SnapshotRequest(BaseModel):
    session_id: str
    label: str = ""


def _get_session_history(
    session_id: str,
    user: dict,
    *,
    require: bool = True,
) -> tuple[Session, EditHistory | None]:
    """Shared helper: resolve session + edit history, raise on error.

    Returns (session, history). If require=True and no history exists,
    raises 400. If require=False, history may be None.
    """
    try:
        session = session_mgr.get(session_id, user["uid"])
    except (KeyError, PermissionError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from None

    history: EditHistory | None = session.edit_history
    if require and history is None:
        raise HTTPException(status_code=400, detail="No edit history in session.")
    return session, history


def _save_restored_dxf(session: Session, doc: object) -> None:
    """Save a restored ezdxf document as the current edited file.

    Called after undo/redo to persist the restored state to disk.
    """
    from cad_dxf_agent.core.save_as import staged_save

    restored_path = session.next_edit_path()
    with staged_save(restored_path, ".dxf", session.original_path, session.working_path) as staged:
        doc.saveas(str(staged))  # type: ignore[union-attr]
    _activate_edited_drawing(session, restored_path)


@app.post("/api/undo")
async def undo(body: UndoRedoRequest, user: dict = Depends(get_user)):
    """Undo the last edit operation, restoring the previous DXF state."""
    session, history = _get_session_history(body.session_id, user)
    async with session_mgr.session_lock(body.session_id):
        if not history.can_undo:
            return {
                "undone": False,
                "message": "Already at initial state — nothing to undo.",
                "can_undo": False,
                "can_redo": history.can_redo,
                "current_label": history.current_label,
                "depth": history.depth,
            }

        library_saved = None
        doc = history.undo()
        if doc is not None:
            try:
                _save_restored_dxf(session, doc)
            except Exception:
                history.redo()
                raise
            if session.document_id:
                library_saved = await _save_work_progress(session, user["uid"])

        return {
            "library_saved": library_saved,
            "library_warning": session.library_warning,
            "undone": True,
            "file_info": session.file_info,
            "message": f"Undone. Now at: {history.current_label}",
            "can_undo": history.can_undo,
            "can_redo": history.can_redo,
            "current_label": history.current_label,
            "depth": history.depth,
        }


@app.post("/api/redo")
async def redo(body: UndoRedoRequest, user: dict = Depends(get_user)):
    """Redo the previously undone edit operation."""
    session, history = _get_session_history(body.session_id, user)
    async with session_mgr.session_lock(body.session_id):
        if not history.can_redo:
            return {
                "redone": False,
                "message": "Already at latest state — nothing to redo.",
                "can_undo": history.can_undo,
                "can_redo": False,
                "current_label": history.current_label,
                "depth": history.depth,
            }

        library_saved = None
        doc = history.redo()
        if doc is not None:
            try:
                _save_restored_dxf(session, doc)
            except Exception:
                history.undo()
                raise
            if session.document_id:
                library_saved = await _save_work_progress(session, user["uid"])

        return {
            "library_saved": library_saved,
            "library_warning": session.library_warning,
            "redone": True,
            "file_info": session.file_info,
            "message": f"Redone. Now at: {history.current_label}",
            "can_undo": history.can_undo,
            "can_redo": history.can_redo,
            "current_label": history.current_label,
            "depth": history.depth,
        }


@app.post("/api/snapshot")
async def create_snapshot(body: SnapshotRequest, user: dict = Depends(get_user)):
    """Create a named snapshot of the current DXF state."""
    _session, history = _get_session_history(body.session_id, user)

    # Get the current document
    doc = history.get_current_doc()
    label = body.label or f"snapshot-{history.depth + 1}"
    history.push(doc, label=label)

    return {
        "message": f"Snapshot created: {label}",
        "label": label,
        "depth": history.depth,
        "can_undo": history.can_undo,
        "can_redo": history.can_redo,
    }


@app.get("/api/history")
async def get_history(session_id: str = Query(...), user: dict = Depends(get_user)):
    """Get edit history timeline for a session."""
    _session, history = _get_session_history(session_id, user, require=False)

    if history is None:
        return {
            "entries": [],
            "current_index": -1,
            "can_undo": False,
            "can_redo": False,
        }

    entries = [{"index": -1, "label": "initial"}]
    labels = history.labels
    for i in range(history.depth):
        entries.append(
            {
                "index": i,
                "label": labels[i],
            }
        )

    return {
        "entries": entries,
        "current_index": history.cursor,
        "current_label": history.current_label,
        "can_undo": history.can_undo,
        "can_redo": history.can_redo,
        "depth": history.depth,
    }


async def _replace_revision(session: Session, content: bytes, ext: str) -> Path:
    directory = session.original_path.parent
    revision = directory / "revision.dxf"
    with TemporaryDirectory(dir=directory) as tmp:
        work = Path(tmp)
        staged = work / "revision.dxf"
        if ext == ".dwg":
            dwg = work / "revision_upload.dwg"
            dwg.write_bytes(content)
            await to_thread.run_sync(
                _convert_dwg_to_dxf, dwg, work, staged, limiter=app.state.dwg_capacity
            )
        else:
            staged.write_bytes(content)
        os.replace(staged, revision)
    reset_review(session)
    session.alignment_result = None
    session.alignment_control_points = None
    session.revision_path = revision
    return revision


@app.post("/api/compare")
async def compare(
    file: UploadFile = File(...),
    session_id: str = Query(...),
    profile: str | None = Query(default=None),
    user: dict = Depends(get_user),
):
    """Upload a revision DXF and compare against the session's master file."""
    with otel_span("cad.web.compare", {"cad.web.session_id": session_id}) as s:
        if not file.filename:
            raise HTTPException(status_code=400, detail="No file provided")

        ext = Path(file.filename).suffix.lower()
        if ext not in (".dxf", ".dwg"):
            raise HTTPException(status_code=400, detail="Comparison requires a .dxf or .dwg file")

        try:
            session = session_mgr.get(session_id, user["uid"])
        except (KeyError, PermissionError) as e:
            raise HTTPException(status_code=404, detail=str(e)) from None

        if session.original_path is None or not session.original_path.exists():
            raise HTTPException(
                status_code=400, detail="No master file loaded. Upload a file first."
            )

        # Save uploaded file — enforce size limit
        content = await file.read()
        if len(content) > MAX_UPLOAD_SIZE:
            raise HTTPException(
                status_code=413,
                detail=f"File too large ({len(content) / 1024 / 1024:.1f} MB). Maximum is 25 MB.",
            )

        session_dir = session.session_dir
        async with session_mgr.session_lock(session_id):
            revision_path = await _replace_revision(session, content, ext)

        try:
            from cad_dxf_agent.core.comparison.engine import ComparisonEngine
            from cad_dxf_agent.models.comparison_schema import ComparisonConfig

            config = ComparisonConfig()
            if profile:
                from cad_dxf_agent.core.profiles import load_profile

                config = ComparisonConfig(profile=load_profile(profile))

            engine = ComparisonEngine()
            result = engine.compare(session.original_path, revision_path, config)

            # Generate outputs
            output_dir = session_dir / "comparison"
            outputs = engine.generate_outputs(
                session.original_path, revision_path, result, output_dir
            )

            # Store in session
            session.comparison_result = result
            session.comparison_changelog = outputs.changelog
            session.diff_overlay_path = outputs.diff_overlay_path

            # Render diff overlay preview
            if outputs.diff_overlay_path and outputs.diff_overlay_path.exists():
                try:
                    from cad_dxf_agent.core.renderer import render_dxf_to_png

                    render_result = render_dxf_to_png(
                        outputs.diff_overlay_path, session_dir / "comparison.png"
                    )
                    if render_result.success:
                        session.diff_overlay_render = render_result.output_path
                except Exception as e:
                    logger.warning("Comparison render failed (non-fatal): %s", e)

            s.set_attribute("cad.compare.total_changes", result.total_changes)

            return _build_typed_compare_response(result, outputs)

        except FileNotFoundError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        except ComparisonSourceChangedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as e:
            logger.error("Comparison failed: %s", e, exc_info=True)
            raise HTTPException(status_code=500, detail="Comparison failed") from None


@app.get("/api/dxf")
async def get_dxf_file(
    session_id: str = Query(...),
    render_type: str = Query("original", alias="type"),
    plan_view: bool = False,
    user: dict = Depends(get_user),
):
    """Serve the native file, or an XY display copy for the workstation viewer."""
    try:
        session = session_mgr.get(session_id, user["uid"])
    except (KeyError, PermissionError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from None

    dxf_map: dict[str, Path | None] = {
        "original": session.original_path,
        "edited": session.edited_path,
        "comparison": session.diff_overlay_path,
        "revision": session.revision_path,
    }
    path = dxf_map.get(render_type)

    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail=f"No {render_type} DXF available")

    if plan_view:
        from cad_dxf_agent.core.plan_view import projected_view

        async with session_mgr.session_lock(session_id):
            view = await asyncio.to_thread(projected_view, path, session.context)
        if view is not None:
            return Response(view, media_type="application/dxf")

    return FileResponse(
        path=str(path),
        media_type="application/dxf",
        filename=f"{render_type}.dxf",
    )


def _session_pdf(session_id: str, uid: str) -> tuple[Path, str]:
    try:
        session = session_mgr.get(session_id, uid)
    except (KeyError, PermissionError) as exc:
        raise HTTPException(status_code=404, detail="Session not found") from exc
    source = session.original_path.parent / "upload.pdf"
    if not source.is_file():
        raise HTTPException(status_code=409, detail="This session has no original PDF.")
    filename = Path(str(session.file_info.get("filename") or source.name).replace("\\", "/")).name
    return source, filename


@app.get("/api/pdf/page")
async def pdf_source_page(
    session_id: str, page: int = Query(..., ge=1), user: dict = Depends(get_user)
):
    source, _ = _session_pdf(session_id, user["uid"])
    try:
        with BytesIO() as png:
            frame, count = render_page(source, page, png)
            return Response(
                png.getvalue(),
                media_type="image/png",
                headers={
                    "X-PDF-Frame": frame.model_dump_json(),
                    "X-PDF-Pages": str(count),
                    "Cache-Control": "private, no-store",
                },
            )
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/pdf/markups")
async def pdf_source_markups(
    session_id: str, page: int = Query(..., ge=1), user: dict = Depends(get_user)
) -> PageMarkups:
    source, _ = _session_pdf(session_id, user["uid"])
    try:
        return read_page_markups(source, page)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/pdf/redline")
def pdf_redline(
    session_id: str = Form(...),
    drawing: UploadFile = File(...),
    page: int | None = Form(None, ge=1),
    slot: int | None = Form(None, ge=1),
    handle: str | None = Form(None, max_length=64),
    approved: UploadFile | None = File(None),
    locate: bool = Form(False),
    registered_handle: str | None = Form(None, max_length=64),
    control: list[str] | None = Form(None),
    registration: UploadFile | None = File(None),
    user: dict = Depends(get_user),
):
    from .redline import review_native_edit

    source, _ = _session_pdf(session_id, user["uid"])
    return review_native_edit(
        source,
        drawing,
        page,
        slot,
        handle,
        approved,
        locate=locate,
        registered_handle=registered_handle,
        controls=control,
        registration=registration,
    )


@app.post("/api/pdf/label")
async def pdf_label(
    body: PdfLabelRequest, user: dict = Depends(get_user)
) -> ReviewedLabel | SuggestedLabel:
    source, _ = _session_pdf(body.session_id, user["uid"])
    try:
        return await review_source_label(source, body)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/pdf/calibration")
async def pdf_calibration(body: PdfCalibrationRequest, user: dict = Depends(get_user)):
    source, _ = _session_pdf(body.session_id, user["uid"])
    try:
        return review_calibration(source, body)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_input=False)[0]["msg"]) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/pdf/length")
async def pdf_length(body: PdfLengthRequest, user: dict = Depends(get_user)):
    source, _ = _session_pdf(body.session_id, user["uid"])
    try:
        return measure_source_length(source, body)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/pdf/path")
async def pdf_path(body: PdfTraceRequest, user: dict = Depends(get_user)):
    source, _ = _session_pdf(body.session_id, user["uid"])
    try:
        return measure_source_path(source, body)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/pdf/area")
async def pdf_area(body: PdfAreaRequest, user: dict = Depends(get_user)):
    source, _ = _session_pdf(body.session_id, user["uid"])
    try:
        return measure_source_area(source, body)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/pdf/review")
async def pdf_measurement_review(
    body: PdfReviewRequest, marked: bool = False, user: dict = Depends(get_user)
):
    from cad_dxf_agent.core.pdf_measure_highlights import export_review

    source, filename = _session_pdf(body.session_id, user["uid"])
    try:
        with reviewed_source_measurement(source, body) as (actual, page):
            if not marked:
                return actual
            with TemporaryDirectory(prefix="cad-pdf-review-") as work:
                output = Path(work) / "measurement-review.pdf"
                export_review(page, actual, filename, output)
                return Response(
                    output.read_bytes(),
                    media_type="application/pdf",
                    headers={
                        "Cache-Control": "private, no-store",
                        "Content-Disposition": 'attachment; filename="measurement-review.pdf"',
                    },
                )
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _library_dxf_preview(source: Path) -> Path:
    """Publish the PNG only after rendering the selected revision succeeds."""
    from cad_dxf_agent.core.renderer import render_dxf_to_png
    from cad_dxf_agent.core.save_as import staged_save

    target = source.with_suffix(".png")
    with staged_save(target, ".png", source, overwrite=True) as staging:
        result = render_dxf_to_png(source, staging, max_entities=RENDER_ENTITY_LIMIT)
        if not result.success:
            logger.warning("Library DXF preview failed: %s", result.error)
            raise HTTPException(
                422, "Preview unavailable for this drawing. The DXF is available to download."
            )
    return target


@app.get("/api/render")
async def render(
    session_id: str = Query(...),
    render_type: str = Query("original", alias="type"),
    user: dict = Depends(get_user),
):
    """Return a PNG render of the drawing."""
    try:
        session = session_mgr.get(session_id, user["uid"])
    except (KeyError, PermissionError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from None

    if session.document_id and render_type in ("original", "edited"):
        async with session_mgr.session_lock(session_id):
            original = render_type == "original"
            path = session.original_render if original else session.edited_render
            source = session.original_path if original else session.edited_path
            if source is not None and (path is None or not path.is_file()):
                try:
                    path = await asyncio.to_thread(_library_dxf_preview, source)
                except OSError as exc:
                    logger.warning("Library preview storage failed", exc_info=True)
                    raise HTTPException(
                        503, "Could not save the drawing preview. Please retry."
                    ) from exc
                if original:
                    session.original_render = path
                else:
                    session.edited_render = path
                session_mgr.save_metadata(session)
    else:
        path = {
            "original": session.original_render,
            "edited": session.edited_render,
            "diff": session.diff_render,
            "comparison": session.diff_overlay_render,
        }.get(render_type)
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail=f"No {render_type} render available")

    return FileResponse(
        path=str(path),
        media_type="image/png",
        filename=f"{render_type}.png",
        headers={"Cache-Control": "private, no-store"},
    )


@app.get("/api/download")
async def download(
    session_id: str = Query(...),
    output_format: Literal["dxf", "dwg"] = Query("dxf", alias="format"),
    user: dict = Depends(get_user),
):
    """Download the edited file as DXF or DWG.

    Query params:
        format: "dxf" (default) or "dwg" (converts via ODA before download).
    """
    try:
        session = session_mgr.get(session_id, user["uid"])
    except (KeyError, PermissionError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from None

    if session.edited_path is None or not session.edited_path.exists():
        raise HTTPException(
            status_code=404, detail="No edited file available. Run /api/apply first."
        )

    original_name = session.file_info.get("filename", "drawing.dxf")
    stem = Path(original_name).stem

    if output_format == "dwg":
        from starlette.background import BackgroundTask

        with ExitStack() as cleanup:
            directory = Path(cleanup.enter_context(TemporaryDirectory(prefix="cad-dwg-download-")))
            source = directory / "approved.dxf"
            async with session_mgr.session_lock(session_id):
                if session.edited_path is None or not session.edited_path.exists():
                    raise HTTPException(404, "No edited file available. Run /api/apply first.")
                await to_thread.run_sync(shutil.copyfile, session.edited_path, source)
            dwg_path = directory / "drawing.dwg"
            await to_thread.run_sync(
                _export_edited_dwg, source, dwg_path, limiter=app.state.dwg_capacity
            )
            return FileResponse(
                dwg_path,
                media_type="application/octet-stream",
                filename=f"{stem}_edited.dwg",
                background=BackgroundTask(cleanup.pop_all().close),
            )

    # Default: DXF download
    download_name = f"{stem}_edited.dxf"
    return FileResponse(
        path=str(session.edited_path),
        media_type="application/dxf",
        filename=download_name,
    )


# ---------------------------------------------------------------------------
# Revision pipeline endpoints
# ---------------------------------------------------------------------------


def _parse_control_points(
    raw: list[str] | None,
) -> list[tuple[tuple[float, float], tuple[float, float]]] | None:
    """Parse control-point strings like '0,0:5,3' into typed tuples."""
    if not raw:
        return None
    pairs: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for token in raw:
        master_str, _, rev_str = token.partition(":")
        if not rev_str:
            raise ValueError(f"Invalid control point format (expected mx,my:rx,ry): {token!r}")
        mx, my = (float(v) for v in master_str.split(","))
        rx, ry = (float(v) for v in rev_str.split(","))
        pairs.append(((mx, my), (rx, ry)))
    return pairs


@app.post("/api/revision/upload")
async def revision_upload(
    file: UploadFile = File(...),
    user: dict = Depends(get_user),
    session_id: str = Query(...),
):
    """Upload a revision DXF to an existing session."""
    with otel_span("cad.web.revision.upload", {"cad.web.session_id": session_id}):
        if not file.filename:
            raise HTTPException(status_code=400, detail="No file provided")

        ext = Path(file.filename).suffix.lower()
        if ext not in (".dxf", ".dwg"):
            raise HTTPException(
                status_code=400, detail="Revision upload requires a .dxf or .dwg file"
            )

        try:
            session = session_mgr.get(session_id, user["uid"])
        except (KeyError, PermissionError) as e:
            raise HTTPException(status_code=404, detail=str(e)) from None

        # Enforce size limit
        content = await file.read()
        if len(content) > MAX_UPLOAD_SIZE:
            raise HTTPException(
                status_code=413,
                detail=f"File too large ({len(content) / 1024 / 1024:.1f} MB). Maximum is 25 MB.",
            )

        async with session_mgr.session_lock(session_id):
            await _replace_revision(session, content, ext)

        return {"session_id": session.session_id, "filename": file.filename}


@app.post("/api/revision/align")
async def revision_align(body: RevisionAlignRequest, user: dict = Depends(get_user)):
    """Run alignment between master and revision with optional control points."""
    with otel_span("cad.web.revision.align", {"cad.web.session_id": body.session_id}):
        try:
            session = session_mgr.get(body.session_id, user["uid"])
        except (KeyError, PermissionError) as e:
            raise HTTPException(status_code=404, detail=str(e)) from None

        if session.original_path is None or not session.original_path.exists():
            raise HTTPException(
                status_code=400, detail="No master file loaded. Upload a file first."
            )
        if session.revision_path is None or not session.revision_path.exists():
            raise HTTPException(
                status_code=400,
                detail="No revision file uploaded. Use /api/revision/upload first.",
            )

        try:
            from cad_dxf_agent.core.comparison.alignment import align_sources
            from cad_dxf_agent.models.comparison_schema import AlignmentConfig

            control_points = _parse_control_points(body.control_points)
            config = AlignmentConfig(
                enabled=True, control_points=control_points, control_point_units="native"
            )

            result = align_sources(session.original_path, session.revision_path, config)
            reset_review(session)
            session.alignment_result = result
            session.alignment_control_points = control_points

            return {
                "method": result.method.value,
                "confidence": result.confidence,
                "translation": list(result.translation),
                "rotation_deg": result.rotation_deg,
                "guidance": result.guidance,
                "diagnostics": {
                    "rms_residual": result.diagnostics.rms_residual,
                    "overlap_ratio": result.diagnostics.overlap_ratio,
                    "match_count": result.diagnostics.match_count,
                    "attempts": [
                        {"method": a.method, "success": a.success, "confidence": a.confidence}
                        for a in result.diagnostics.attempts
                    ],
                },
            }

        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        except Exception as e:
            logger.error("Alignment failed: %s", e, exc_info=True)
            raise HTTPException(status_code=500, detail="Alignment failed") from None


def _change_spatial(changes: list, change_index: int) -> dict:
    """Extract centroid and bbox from a comparison change for the diff response."""
    if change_index < 0 or change_index >= len(changes):
        return {"from_point": None, "to_point": None, "bbox": None}
    change = changes[change_index]

    def _snap_centroid(snap):
        if snap is None:
            return None
        c = snap.centroid
        return {"x": round(c.x, 4), "y": round(c.y, 4)}

    bbox = change.bbox
    return {
        "from_point": _snap_centroid(change.master_snapshot),
        "to_point": _snap_centroid(change.revision_snapshot),
        "bbox": (
            {
                "min_x": round(bbox[0], 4),
                "min_y": round(bbox[1], 4),
                "max_x": round(bbox[2], 4),
                "max_y": round(bbox[3], 4),
            }
            if bbox
            else None
        ),
    }


@app.post("/api/revision/diff")
async def revision_diff(body: RevisionDiffRequest, user: dict = Depends(get_user)):
    """Run comparison and generate revision ops."""
    with otel_span("cad.web.revision.diff", {"cad.web.session_id": body.session_id}):
        try:
            session = session_mgr.get(body.session_id, user["uid"])
        except (KeyError, PermissionError) as e:
            raise HTTPException(status_code=404, detail=str(e)) from None

        if session.original_path is None or not session.original_path.exists():
            raise HTTPException(
                status_code=400, detail="No master file loaded. Upload a file first."
            )
        if session.revision_path is None or not session.revision_path.exists():
            raise HTTPException(
                status_code=400,
                detail="No revision file uploaded. Use /api/revision/upload first.",
            )

        try:
            from cad_dxf_agent.core.comparison.approval import build_initial_approvals
            from cad_dxf_agent.core.comparison.engine import ComparisonEngine
            from cad_dxf_agent.core.comparison.revision_ops import comparison_result_to_ops
            from cad_dxf_agent.models.comparison_schema import AlignmentConfig, ComparisonConfig

            # Build config — reuse control points from prior align step if available
            alignment_config = AlignmentConfig(
                enabled=True,
                control_points=session.alignment_control_points,
                control_point_units="native",
            )
            loaded_profile = None
            if body.profile:
                from cad_dxf_agent.core.profiles import load_profile

                loaded_profile = load_profile(body.profile)
            config = ComparisonConfig(alignment=alignment_config, profile=loaded_profile)

            engine = ComparisonEngine()
            result = engine.compare(session.original_path, session.revision_path, config)

            ops = comparison_result_to_ops(result)
            approval_set = build_initial_approvals(ops)

            # Generate outputs for changelog
            session_dir = session.session_dir
            output_dir = session_dir / "comparison"
            outputs = engine.generate_outputs(
                session.original_path, session.revision_path, result, output_dir
            )
            reset_review(session)
            session.comparison_result = result
            session.revision_ops = ops
            session.approval_set = approval_set
            session.comparison_changelog = outputs.changelog
            session.diff_overlay_path = outputs.diff_overlay_path

            session.revision_review_token = uuid4().hex
            session.revision_comparison_token = session.revision_review_token
            diff_response: dict = {
                "review_token": session.revision_review_token,
                "summary": result.summary,
                "total_changes": result.total_changes,
                "changelog": outputs.changelog.to_json(),
                "ops": [
                    {
                        "op_id": op.op_id,
                        "op_type": op.op_type.value,
                        "target_handle": op.target_handle,
                        "target_layer": op.target_layer,
                        "description": op.description,
                        "confidence": op.confidence,
                        "requires_force": op.confidence
                        < approval_set.config.force_required_threshold,
                        "status": approval_set.get_decision(op.op_id).status.value
                        if approval_set.get_decision(op.op_id)
                        else "unknown",
                        **_change_spatial(result.changes, op.change_index),
                    }
                    for op in ops
                ],
            }
            if result.warnings:
                diff_response["warnings"] = result.warnings
            from cad_dxf_agent.core.comparison.changelog import generate_summary

            diff_summary = generate_summary(result)
            diff_response["diff_summary"] = {
                "headline": diff_summary.headline,
                "warnings": diff_summary.warnings,
                "by_layer": diff_summary.by_layer,
            }
            return diff_response

        except ComparisonSourceChangedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as e:
            logger.error("Diff failed: %s", e, exc_info=True)
            raise HTTPException(status_code=500, detail="Diff failed") from None


def _decision_snapshot(session: Session) -> dict:
    approval_set = session.approval_set
    return {
        "comparison_token": session.revision_comparison_token,
        "review_token": session.revision_review_token,
        "ops": [{"op_id": d.op_id, "status": d.status.value} for d in approval_set.decisions],
        "pending_count": len(approval_set.pending_op_ids),
        "approved_count": len(approval_set.approved_op_ids),
        "rejected_count": len(approval_set.rejected_op_ids),
    }


def _record_revision_decisions(session: Session, body: RevisionApproveRequest, uid: str) -> dict:
    intent = (
        (body.review_token, tuple((item.op_id, item.action) for item in body.approvals))
        if body.review_token is not None
        else None
    )
    if intent is not None and body.review_token != session.revision_review_token:
        if intent == session.last_revision_decision:
            return _decision_snapshot(session)
        raise HTTPException(
            status_code=409,
            detail={
                "message": "The revision review changed. Check the current decisions.",
                "current_review": _decision_snapshot(session) if session.approval_set else None,
            },
        )
    if session.approval_set is None:
        raise HTTPException(
            status_code=400, detail="No ops to approve. Run /api/revision/diff first."
        )
    if not body.approvals:
        return _decision_snapshot(session)

    from cad_dxf_agent.core.comparison.approval import approval_error, approve_op, reject_op
    from cad_dxf_agent.models.comparison_schema import ApprovalStatus, RevisionReviewer

    reviewer = RevisionReviewer(source="browser_session", identifier=uid)
    approval_set = session.approval_set.model_copy(deep=True)
    ops = {op.op_id: op for op in session.revision_ops or []}
    for item in body.approvals:
        if item.action == "approve":
            op = ops.get(item.op_id)
            if op is None:
                raise ValueError(f"No revision operation found for op_id={item.op_id!r}")
            if error := approval_error(op, ApprovalStatus.APPROVED, approval_set.config):
                raise ValueError(error)
            approve_op(approval_set, item.op_id, reviewer=reviewer)
        else:
            reject_op(approval_set, item.op_id, reviewer=reviewer)
    discard_bundle(session)
    session.approval_set = approval_set
    session.revision_review_token = uuid4().hex
    session.last_revision_decision = intent
    return _decision_snapshot(session)


@app.post("/api/revision/approve")
async def revision_approve(body: RevisionApproveRequest, user: dict = Depends(get_user)):
    """Approve or reject individual revision ops."""
    with otel_span("cad.web.revision.approve", {"cad.web.session_id": body.session_id}):
        try:
            session = session_mgr.get(body.session_id, user["uid"])
        except (KeyError, PermissionError) as e:
            raise HTTPException(status_code=404, detail=str(e)) from None

        async with session_mgr.session_lock(body.session_id):
            try:
                return _record_revision_decisions(session, body, user["uid"])
            except HTTPException:
                raise
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from None
            except Exception:
                logger.exception("Revision approval failed")
                raise HTTPException(status_code=500, detail="Approve failed") from None


def _apply_revision(session: Session, idempotency_key: str | None) -> dict:
    """Apply or replay while holding the session mutation lock."""
    import ezdxf

    from cad_dxf_agent.core.comparison.applier import RevisionApplier
    from cad_dxf_agent.core.comparison.bundle import export_bundle
    from cad_dxf_agent.core.plan_converter import drawing_digest

    expected_sources = session.comparison_result.source_sha256
    source_hashes(session.original_path, session.revision_path, expected_sources)
    attempt = apply_attempt(session, idempotency_key) if idempotency_key else None
    if attempt and attempt.response is not None:
        source_hashes(session.original_path, session.revision_path, expected_sources)
        return attempt.response
    master_doc = ezdxf.readfile(str(session.original_path))
    applier = RevisionApplier(master_doc)
    apply_result = applier.apply(session.revision_ops, session.approval_set)
    bundle_dir = Path(mkdtemp(prefix="revision-bundle-", dir=session.original_path.parent))
    try:
        bundle = export_bundle(
            master_path=session.original_path,
            revision_path=session.revision_path,
            comparison_result=session.comparison_result,
            apply_result=apply_result,
            ops=session.revision_ops,
            approval_set=session.approval_set,
            updated_doc=master_doc,
            output_dir=bundle_dir,
        )
        seal_archive(bundle_dir)
        digest = drawing_digest(bundle_dir / "revision_bundle.zip") if attempt else None
        source_hashes(session.original_path, session.revision_path, expected_sources)
    except BaseException:
        shutil.rmtree(bundle_dir, ignore_errors=True)
        raise
    discard_bundle(session)
    session.apply_result = apply_result
    session.bundle_dir = bundle_dir

    response = {
        "run_id": apply_result.run_id,
        "success_count": apply_result.success_count,
        "failure_count": apply_result.failure_count,
        "bundle_dir": str(bundle.bundle_dir),
        "apply_outcome": bundle.metadata["apply_outcome"],
    }

    if attempt:
        response.update(review_token=attempt.review_token, bundle_sha256=digest)
        attempt.response = response
        session.bundle_sha256 = digest
    return response


@app.post("/api/revision/apply")
async def revision_apply(
    body: RevisionApplyRequest,
    user: dict = Depends(get_user),
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", min_length=1, max_length=256, pattern=r"\S")
    ] = None,
):
    """Apply approved revision ops and generate a bundle."""
    with otel_span("cad.web.revision.apply", {"cad.web.session_id": body.session_id}):
        try:
            session = session_mgr.get(body.session_id, user["uid"])
        except (KeyError, PermissionError) as e:
            raise HTTPException(status_code=404, detail=str(e)) from None

        async with session_mgr.session_lock(body.session_id):
            if body.review_token is not None and body.review_token != session.revision_review_token:
                raise HTTPException(
                    status_code=409,
                    detail="The revision review changed. Review the current changes.",
                )
            if idempotency_key in session.revision_apply_attempts and session.revision_ops is None:
                raise HTTPException(
                    status_code=409,
                    detail="The revision review was superseded. Compare the drawings again.",
                )
            if session.revision_ops is None or session.approval_set is None:
                raise HTTPException(
                    status_code=400,
                    detail="No revision ops. Run /api/revision/diff first.",
                )

            try:
                return _apply_revision(session, idempotency_key)
            except (ComparisonSourceChangedError, RevisionApplyConflictError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except Exception as e:
                logger.error("Apply failed: %s", e, exc_info=True)
                raise HTTPException(
                    status_code=500,
                    detail="Apply failed",
                ) from None


@app.get("/api/revision/download")
async def revision_download(
    session_id: str = Query(...),
    run_id: str | None = Query(None),
    user: dict = Depends(get_user),
):
    """Download the published revision bundle, optionally verifying the apply run."""
    from zipfile import BadZipFile

    from fastapi.responses import StreamingResponse
    from starlette.background import BackgroundTask

    try:
        session = session_mgr.get(session_id, user["uid"])
    except (KeyError, PermissionError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from None

    if session.bundle_dir is None or not session.bundle_dir.exists():
        raise HTTPException(
            status_code=404,
            detail="No bundle available. Run /api/revision/apply first.",
        )

    try:
        published_id, archive = open_archive(
            session.bundle_dir, session.original_path, session.revision_path, session.bundle_sha256
        )
    except (OSError, ValueError, KeyError, TypeError, BadZipFile):
        raise HTTPException(
            status_code=409, detail="Revision bundle unavailable. Apply again."
        ) from None
    if run_id is not None and run_id != published_id:
        archive.close()
        raise HTTPException(
            status_code=409, detail="This revision bundle was superseded. Review the current run."
        )

    def chunks():
        with archive:
            while chunk := archive.read(65536):
                yield chunk

    return StreamingResponse(
        chunks(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="revision_bundle.zip"'},
        background=BackgroundTask(archive.close),
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _export_edited_dwg(source: Path, destination: Path) -> None:
    from ezdxf.addons import odafc

    from cad_dxf_agent.core.dwg_export import TableExportError, export_dwg

    try:
        export_dwg(source, destination)
    except TableExportError as exc:
        raise HTTPException(
            422, f"{exc} Download the edited DXF and check the table in CAD."
        ) from None
    except odafc.ODAFCNotInstalledError:
        raise HTTPException(
            422,
            "DWG export requires ODA File Converter on the server. "
            "Download the edited DXF or ask the operator to configure ODA.",
        ) from None
    except Exception:
        logger.exception("Could not export the edited drawing as DWG")
        raise HTTPException(
            422, "DWG conversion failed. The edited DXF is available to download."
        ) from None


def _convert_dwg_to_dxf(dwg_path: Path, output_dir: Path, dest_path: Path) -> list[str]:
    """Convert a DWG file to DXF via ODA, copy to dest_path.

    Returns any conversion warnings.
    Raises HTTPException on failure.
    """
    from cad_dxf_agent.core.converter import convert_to_dxf

    result = convert_to_dxf(dwg_path, output_dir=output_dir)
    if not result.success:
        logger.error("DWG conversion failed — raw error: %s", result.error)
        detail = _user_friendly_conversion_error(result.error, ".dwg")
        raise HTTPException(status_code=422, detail=detail)
    shutil.copy2(str(result.output_path), str(dest_path))
    return result.warnings


def _user_friendly_conversion_error(raw_error: str | None, ext: str) -> str:
    """Map internal converter errors to user-facing messages."""
    if not raw_error:
        return f"Could not process your {ext} file. Please try a different file."
    lower = raw_error.lower()
    if "no pdf library" in lower or "pip install" in lower:
        return (
            "PDF processing is temporarily unavailable. Please try uploading a .dxf file instead."
        )
    if "no vector geometry" in lower or "raster" in lower:
        return (
            "This PDF appears to be a scanned image, not a vector drawing. "
            "Please export as DXF from your CAD software."
        )
    if "no pages" in lower:
        return "This PDF has no pages. Please check the file and try again."
    if "oda file converter" in lower:
        return (
            "DWG import requires ODA File Converter on the server. "
            "Upload a DXF or ask the operator to configure ODA."
        )
    return f"Could not convert your {ext} file. Please try exporting as DXF from your CAD software."


def _get_stage_executor():
    """Create a StagePipelineExecutor with all registered handlers."""
    from cad_dxf_agent.llm.stage_executor import StagePipelineExecutor
    from cad_dxf_agent.llm.stage_handlers.analyze_handler import AnalyzeHandler
    from cad_dxf_agent.llm.stage_handlers.compliance_handler import ComplianceHandler
    from cad_dxf_agent.llm.stage_handlers.detect_zones_handler import DetectZonesHandler

    executor = StagePipelineExecutor()
    executor.register("analyze", AnalyzeHandler())
    executor.register("detect_zones", DetectZonesHandler())
    executor.register("compliance_check", ComplianceHandler())
    return executor


def _enrich_with_objective(
    response: dict,
    objective: ObjectiveClassification | None,
) -> dict:
    """Add objective classification metadata to a response dict.

    Populates request_class, objective_tag, document_family, and stage_pipeline.
    Strategy lookup runs here so every response carries pipeline metadata.
    Backward compatible — fields are additive. Existing clients ignore them.
    """
    if objective is None:
        return response
    response["request_class"] = getattr(objective, "request_class", None)
    if response["request_class"] is not None:
        response["request_class"] = str(response["request_class"])
    tag = getattr(objective, "objective_tag", None)
    response["objective_tag"] = str(tag) if tag is not None else None
    family = getattr(objective, "document_family", None)
    response["document_family"] = str(family) if family is not None else None

    # Strategy lookup — populate stage_pipeline so consumers see which
    # stages *would* run for this classification. Actual dispatch still
    # uses the TaskFamily if/elif chain; stage execution comes later.
    try:
        from cad_dxf_agent.llm.strategy_registry import StrategyRegistry

        registry = StrategyRegistry()
        pipeline_def = registry.lookup(objective.request_class, objective.objective_tag)
        response["stage_pipeline"] = pipeline_def.model_dump()
    except Exception:
        logger.debug("Strategy lookup failed, skipping stage_pipeline", exc_info=True)

    return response


def _enrich_with_precision(
    changeset: ChangeSet,
    context: DrawingContext,
    rule_config: Any,
    client_metadata: dict | None,
) -> tuple[list[dict] | None, list[dict] | None]:
    """Build precision enrichment data from client_metadata.

    Returns (ambiguity_candidates, precision_actions) — both None if no
    precision controls are present.
    """
    from cad_dxf_agent.core.precision_filter import (
        apply_entity_filter,
        apply_exact_delta,
        build_action_details,
        build_match_candidates,
        parse_precision_controls,
    )

    controls = parse_precision_controls(client_metadata)
    if controls is None:
        return None, None

    # Apply exact delta overrides to move operations
    if controls.exact_delta:
        changeset.operations = apply_exact_delta(changeset.operations, controls.exact_delta)

    # Build match candidates for ambiguity reporting
    filtered = apply_entity_filter(list(context.entities), controls)
    candidates = build_match_candidates(filtered, controls)
    candidates_dicts = [c.model_dump() for c in candidates] if candidates else None

    # Build action details
    from cad_dxf_agent.core.validators import validate_changeset

    details = build_action_details(
        changeset, context, validate_changeset(changeset, context, rule_config)
    )
    details_dicts = [d.model_dump() for d in details] if details else None

    return candidates_dicts, details_dicts


MAX_SELECTION_ENTITIES = 50


class SelectionError(ValueError):
    """A browser request cannot be grounded in the active drawing selection."""


def _resolve_selection(
    regions: list[dict] | None, context: DrawingContext, *, edit: bool
) -> list[EntityRef]:
    handles: dict[str, None] = {}
    for region in regions or []:
        values = region.get("handles", [])
        if not isinstance(values, list):
            raise SelectionError("Select entities in the drawing and try again.")
        for value in values:
            if not isinstance(value, str) or not value.strip():
                raise SelectionError("A selected entity has no handle. Select it again.")
            handles[value.strip().upper()] = None
            if edit and len(handles) > MAX_SELECTION_ENTITIES:
                raise SelectionError(f"Select at most {MAX_SELECTION_ENTITIES} entities per edit.")
    if not handles:
        return []
    targets = []
    for handle in handles:
        entity = context.index.get_by_handle(handle)
        if entity is None:
            raise SelectionError(
                "A selected entity is missing from the current drawing. Select it again."
            )
        targets.append(entity)
    return targets


def _augment_prompt_with_selection(
    prompt: str,
    selected_regions: list[dict] | None,
    context: DrawingContext,
) -> str:
    """Prepend active selection context to the user prompt.

    When the user has selected entities in the viewer, this injects their
    handles and metadata into the prompt so the LLM can resolve references
    like "selected item", "this", "the thing I clicked" to specific entities.
    """
    if not selected_regions:
        return prompt

    handles = selected_regions[0].get("handles", []) if selected_regions else []
    if not handles:
        return prompt

    total_selected = len(handles)
    truncated = total_selected > MAX_SELECTION_ENTITIES
    if truncated:
        handles = handles[:MAX_SELECTION_ENTITIES]

    entity_map = {h: context.index.get_by_handle(h) for h in handles}
    protected = {
        layer.upper() for layer in context.get_protected_layers(cad_settings.protected_layers)
    }

    has_protected = any(
        entity_map.get(h) and entity_map[h].layer.upper() in protected for h in handles
    )

    lines: list[str] = []
    for h in handles:
        ent = entity_map.get(h)
        if ent is None:
            continue
        desc = f'Handle "{h}" — {ent.entity_type.value} on layer {ent.layer}'
        if ent.text_content:
            desc += f': "{ent.text_content[:60]}"'
        if ent.block_name:
            desc += f" ({ent.block_name})"
        if ent.insert_point:
            desc += f" at ({ent.insert_point.x:.1f}, {ent.insert_point.y:.1f})"
        if ent.layer.upper() in protected:
            desc += " [PROTECTED — cannot be edited]"
        lines.append(f"- {desc}")

    if truncated:
        lines.append(
            f"- ... and {total_selected - MAX_SELECTION_ENTITIES} more"
            f" (showing first {MAX_SELECTION_ENTITIES})"
        )

    if not lines:
        return prompt

    count = total_selected if truncated else len(lines)
    entity_word = "entity" if count == 1 else "entities"
    protected_instruction = (
        "Entities marked [PROTECTED] are on protected layers and MUST NOT be targeted"
        " by edit operations.\n"
        if has_protected
        else ""
    )
    selection_block = (
        f"[ACTIVE SELECTION]\n"
        f"The user has selected {count} {entity_word} in the viewer:\n" + "\n".join(lines) + "\n"
        f'When the user says "selected", "this", "these", or "the selected '
        f'{entity_word}", target {"this entity" if count == 1 else "these entities"} '
        f"by the handle(s) listed above.\n" + protected_instruction + "[/ACTIVE SELECTION]\n\n"
    )

    return selection_block + prompt


def _takeoff_region(regions: list[dict] | None, context: DrawingContext):
    from cad_dxf_agent.core.region_context import RegionContextBuilder
    from cad_dxf_agent.models.qna_schema import RegionContext

    if not regions:
        return None
    if all("handles" in r and "bounds" not in r for r in regions):
        entities = _resolve_selection(regions, context, edit=False)
        if not entities:
            raise SelectionError("Select at least one entity for the takeoff.")
        return RegionContext(entities=entities, entity_count=len(entities))
    bounds = regions[0].get("bounds")
    coordinates = {"min_x", "min_y", "max_x", "max_y"}
    if len(regions) != 1 or not isinstance(bounds, dict) or not coordinates.issubset(bounds):
        raise SelectionError("Select one drawing area or a set of entity handles for the takeoff.")
    region = _parse_selected_region(regions)
    if region is None:
        raise SelectionError("Select a valid area in drawing coordinates for the takeoff.")
    from math import isfinite

    from shapely.geometry import Polygon

    from cad_dxf_agent.models.region_schema import CoordinateSpace, RegionType

    if (
        region.coordinate_space != CoordinateSpace.DRAWING
        or not all(isfinite(v) for v in region.bounds.model_dump().values())
        or region.bounds.width < 0
        or region.bounds.height < 0
    ):
        raise SelectionError("Select a valid area in drawing coordinates for the takeoff.")
    if region.source_type == RegionType.CIRCLE_SELECT and (
        region.radius is None
        or not all(isfinite(v) for v in (region.center.x, region.center.y, region.radius))
        or region.radius <= 0
    ):
        raise SelectionError("Select a circle with a center and a positive radius.")
    if region.source_type == RegionType.FREEHAND_LOOP or region.polygon is not None:
        vertices = [(p.x, p.y) for p in region.polygon or []]
        if (
            len(vertices) < 3
            or not all(isfinite(v) for point in vertices for v in point)
            or not Polygon(vertices).is_valid
        ):
            raise SelectionError("Select a closed area with a simple polygon boundary.")
    return RegionContextBuilder(max_entities=context.entity_count, margin=0).build(context, region)


def _parse_selected_region(selected_regions: list[dict] | None):
    """Parse the first selected region dict into a NormalizedRegion, or None."""
    if not selected_regions:
        return None
    try:
        from cad_dxf_agent.models.cad_schema import Point2D
        from cad_dxf_agent.models.region_schema import BoundingBox, NormalizedRegion, RegionType

        r = selected_regions[0]
        bounds = r.get("bounds", {})
        min_x = float(bounds.get("min_x", 0))
        min_y = float(bounds.get("min_y", 0))
        max_x = float(bounds.get("max_x", 0))
        max_y = float(bounds.get("max_y", 0))
        return NormalizedRegion(
            source_type=RegionType(r.get("source_type", "box_select")),
            coordinate_space=r.get("coordinate_space", "drawing"),
            bounds=BoundingBox(min_x=min_x, min_y=min_y, max_x=max_x, max_y=max_y),
            center=r.get("center") or Point2D(x=(min_x + max_x) / 2, y=(min_y + max_y) / 2),
            radius=r.get("radius"),
            polygon=r.get("polygon"),
            page_ref=r.get("page_ref"),
        )
    except (KeyError, ValueError, TypeError):
        logger.debug("Failed to parse selected region", exc_info=True)
        return None


def _describe_op(op) -> str:
    """Build a human-readable description of an operation."""
    from cad_dxf_agent.core.transform_description import PLANAR_TRANSFORMS, describe_transform

    if op.op_type in PLANAR_TRANSFORMS:
        return describe_transform(op, f"entity {op.target_handle}")
    op_type = op.op_type.value if hasattr(op.op_type, "value") else str(op.op_type)

    if op_type == "move_entity":
        dx = op.params.get("dx", 0)
        dy = op.params.get("dy", 0)
        return f"Move entity {op.target_handle} by ({dx}, {dy})"
    elif op_type == "edit_text":
        new_text = op.params.get("new_text", "")
        return f'Change text on entity {op.target_handle} to "{new_text}"'
    elif op_type == "delete_entity":
        return f"Delete entity {op.target_handle} on layer {op.target_layer or '?'}"
    elif op_type == "add_block":
        block_name = op.params.get("block_name", "")
        return f'Insert block "{block_name}" on layer {op.target_layer or "0"}'
    else:
        return f"{op_type} on entity {op.target_handle}"
