"""API v1 — stateless drawing intelligence endpoints for agent consumption.

Every endpoint accepts a DXF file upload and returns structured JSON.
No session, no auth (initially) — designed for CLI tools, CI/CD pipelines,
MCP servers, and AI agents that need headless drawing analysis.

Routes:
    POST /api/v1/analyze     → DrawingContext summary + entity stats
    POST /api/v1/health      → HealthReport (score, issues, evidence)
    POST /api/v1/zones       → ZoneDetectionResult (rooms, areas)
    POST /api/v1/entities    → Filtered entity search
    POST /api/v1/compliance  → ComplianceReport (findings, code refs, score)
    POST /api/v1/takeoff     → Candidate counts
    POST /api/v1/takeoff/measure → Measured quantities and incomplete layer evidence
    POST /api/v1/summary     → Plain-English drawing summary
    POST /api/v1/rfi         → RFI report (missing items, ambiguities)
"""

from __future__ import annotations

import logging
import tempfile
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile

from cad_dxf_agent.core.compliance_rules import check_compliance
from cad_dxf_agent.core.design_ops import TakeoffGenerator
from cad_dxf_agent.core.drawing_summarizer import summarize_drawing
from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.core.rfi_generator import generate_rfi
from cad_dxf_agent.core.takeoff_engine import generate_takeoff
from cad_dxf_agent.core.zone_detector import detect_zones as run_zones
from cad_dxf_agent.models.compliance_schema import BUILTIN_PROFILES
from cad_dxf_agent.models.takeoff_schema import TakeoffReport
from cad_dxf_agent.otel import span as otel_span

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Per-IP rate limiter
# ---------------------------------------------------------------------------


class _RateLimiter:
    """Sliding-window per-IP rate limiter backed by an in-memory dict.

    Not distributed — effective for single-instance Cloud Run deployments.
    For multi-instance deployments, replace with Redis-backed counting.
    """

    def __init__(self, max_requests: int = 60, window_seconds: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._store: dict[str, list[float]] = {}
        self._lock = threading.Lock()
        self._call_count = 0
        self._cleanup_interval = 500  # prune stale IPs every N calls

    def is_allowed(self, ip: str) -> bool:
        """Return True if the request should be allowed; False if rate-limited."""
        now = time.monotonic()
        cutoff = now - self.window_seconds

        with self._lock:
            timestamps = self._store.get(ip, [])
            # Prune timestamps outside the current window.
            timestamps = [ts for ts in timestamps if ts > cutoff]

            if len(timestamps) >= self.max_requests:
                self._store[ip] = timestamps
                return False

            timestamps.append(now)
            self._store[ip] = timestamps

            # Periodically prune stale IPs to prevent unbounded memory growth
            self._call_count += 1
            if self._call_count >= self._cleanup_interval:
                self._call_count = 0
                stale = [k for k, v in self._store.items() if not v or v[-1] <= cutoff]
                for k in stale:
                    del self._store[k]

            return True


_rate_limiter = _RateLimiter(max_requests=60, window_seconds=60.0)


async def _check_rate_limit(request: Request) -> None:
    """FastAPI dependency that enforces per-IP rate limiting.

    Raises HTTP 429 with a Retry-After header when the limit is exceeded.
    """
    ip = request.client.host if request.client else "unknown"
    if not _rate_limiter.is_allowed(ip):
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Max 60 requests per 60 seconds per IP.",
            headers={"Retry-After": str(int(_rate_limiter.window_seconds))},
        )


router = APIRouter(
    prefix="/api/v1",
    tags=["v1-agent"],
    dependencies=[Depends(_check_rate_limit)],
)


def _save_upload(file: UploadFile) -> Path:
    """Save uploaded file to a temp path and return it."""
    if not file.filename:
        raise HTTPException(400, "No filename provided")

    suffix = Path(file.filename).suffix.lower()
    if suffix not in (".dxf", ".dwg"):
        raise HTTPException(400, f"Unsupported file type: {suffix}. Expected .dxf or .dwg")

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False, prefix="cadv1_") as tmp:
        data = file.file.read()
        tmp.write(data)
        tmp.flush()
        return Path(tmp.name)


def _load_context(file: UploadFile):
    """Upload → save → load_dxf → DrawingContext."""
    path = _save_upload(file)
    try:
        return load_dxf(str(path))
    except Exception as e:
        raise HTTPException(400, f"Failed to parse DXF: {e}") from None
    finally:
        path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# POST /api/v1/analyze
# ---------------------------------------------------------------------------


@router.post("/analyze")
async def analyze(file: UploadFile = File(...)):
    """Analyze a DXF file and return a structured drawing context summary.

    Returns entity counts, layer breakdown, entity type distribution,
    and drawing metadata.
    """
    with otel_span("api.v1.analyze"):
        context = _load_context(file)
        index = context.index

        # Layer breakdown
        layers = []
        for layer in context.layers:
            entities = index.get_by_layer(layer.name)
            layers.append(
                {
                    "name": layer.name,
                    "entity_count": len(entities),
                    "color": layer.color,
                }
            )

        # Entity type distribution
        type_counts: dict[str, int] = {}
        for entity in context.entities:
            t = entity.entity_type.value
            type_counts[t] = type_counts.get(t, 0) + 1

        return {
            "entity_count": context.entity_count,
            "layer_count": len(context.layers),
            "layers": layers,
            "entity_types": type_counts,
            "blocks": context.blocks,
            "metadata": context.metadata,
        }


# ---------------------------------------------------------------------------
# POST /api/v1/health
# ---------------------------------------------------------------------------


@router.post("/health")
async def health_check(file: UploadFile = File(...)):
    """Run deterministic health checks on a DXF file.

    Returns a scored health report with categorized issues and
    entity-level evidence references.
    """
    with otel_span("api.v1.health"):
        context = _load_context(file)

        try:
            from cad_dxf_agent.core.health_checker import check_drawing_health
        except ImportError:
            raise HTTPException(501, "Health checker not available") from None

        report = check_drawing_health(context, include_zones=False)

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


# ---------------------------------------------------------------------------
# POST /api/v1/zones
# ---------------------------------------------------------------------------


@router.post("/zones")
async def detect_zones(
    file: UploadFile = File(...),
    layout: str | None = Query(None, description="Inspect one model or paper layout by name"),
):
    """Detect enclosed zones/rooms in a DXF file.

    Returns detected zones with area, perimeter, centroid, and
    inferred room type when text labels are present.
    """
    with otel_span("api.v1.zones"):
        context = _load_context(file)
        try:
            result = run_zones(context, layout=layout)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        zones = []
        for z in result.zones:
            zone_data: dict = {
                "zone_id": z.zone_id,
                "area": z.area,
                "area_unit": z.area_unit,
                "space": z.space,
                "source_handles": z.source_handles,
                "label_handles": z.label_handles,
                "classification_basis": z.classification_basis,
                "wall_geometry": z.wall_geometry,
                "perimeter": z.perimeter,
                "centroid": {"x": z.centroid.x, "y": z.centroid.y, "z": z.centroid.z},
                "boundary_points": len(z.boundary),
                "inferred_type": z.inferred_type,
                "confidence": z.confidence,
            }
            zones.append(zone_data)

        return {
            "zone_count": result.zone_count,
            "total_area": result.total_area,
            "total_area_unit": result.total_area_unit,
            "warnings": result.warnings,
            "zones": zones,
            "unresolved_boundaries": [b.model_dump() for b in result.unresolved_boundaries],
        }


# ---------------------------------------------------------------------------
# POST /api/v1/entities
# ---------------------------------------------------------------------------


@router.post("/entities")
async def search_entities(
    file: UploadFile = File(...),
    layer: str | None = Query(None, description="Filter by layer name"),
    entity_type: str | None = Query(None, description="Filter by entity type (LINE, TEXT, etc.)"),
    text_contains: str | None = Query(None, description="Filter TEXT/MTEXT by content substring"),
    limit: int = Query(100, ge=1, le=1000, description="Max entities to return"),
):
    """Search entities in a DXF file with optional filters.

    Returns matching entities with handles, types, layers, positions,
    and text content.
    """
    with otel_span("api.v1.entities"):
        context = _load_context(file)
        index = context.index

        candidates = index.filter(layer=layer, entity_type=entity_type)

        if text_contains:
            text_matches = index.search_text(text_contains)
            match_handles = {e.handle for e in text_matches}
            candidates = [e for e in candidates if e.handle in match_handles]

        total = len(candidates)
        entities = []
        for e in candidates[:limit]:
            d: dict = {
                "handle": e.handle,
                "type": e.entity_type.value,
                "layer": e.layer,
            }
            if e.insert_point:
                d["x"] = e.insert_point.x
                d["y"] = e.insert_point.y
            if e.text_content:
                d["text"] = e.text_content
            if e.block_name:
                d["block_name"] = e.block_name
            entities.append(d)

        return {
            "total": total,
            "returned": len(entities),
            "truncated": total > limit,
            "entities": entities,
        }


# ---------------------------------------------------------------------------
# POST /api/v1/compliance
# ---------------------------------------------------------------------------


@router.post("/compliance")
async def compliance_check(
    file: UploadFile = File(...),
    profile: str = Query("ibc-2021", description="Compliance profile (ada, ibc-2021, residential)"),
):
    """Run regulation-aware compliance validation on a DXF file.

    Checks the drawing against a building code profile and returns
    a structured report with findings, code references, and score.
    """
    with otel_span("api.v1.compliance"):
        context = _load_context(file)

        if profile not in BUILTIN_PROFILES:
            raise HTTPException(
                422,
                f"Unknown profile: {profile}. Available: {', '.join(BUILTIN_PROFILES)}",
            )

        report = check_compliance(context, profile=profile)

        # model_dump() + computed properties (passed/score are @property)
        # + rename profile_name → profile for API consistency
        result = report.model_dump()
        result["profile"] = result.pop("profile_name")
        result["passed"] = report.passed
        result["score"] = report.score
        return result


# ---------------------------------------------------------------------------
# POST /api/v1/takeoff
# ---------------------------------------------------------------------------


@router.post("/takeoff")
async def takeoff(file: UploadFile = File(...)):
    """Generate automated quantity takeoff from a DXF file.

    Returns counted items grouped by category with entity-level
    evidence (source handles).
    """
    with otel_span("api.v1.takeoff"):
        context = _load_context(file)
        generator = TakeoffGenerator()
        result = generator.generate(context, prompt="full takeoff")

        return result.model_dump()


@router.post("/takeoff/measure")
def measured_takeoff(
    file: UploadFile = File(...),
    unit: str | None = Query(None, description="Model-space output unit: mm, cm, m, in, ft or yd"),
    join_mm: float | None = Query(None, gt=0, allow_inf_nan=False),
) -> TakeoffReport:
    """Measure drawing quantities. Omit unit for the native all-layout report."""
    with otel_span("api.v1.takeoff.measure"):
        context = _load_context(file)
        try:
            return generate_takeoff(context, unit=unit, join_mm=join_mm)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None


# ---------------------------------------------------------------------------
# POST /api/v1/summary
# ---------------------------------------------------------------------------


@router.post("/summary")
async def summary(file: UploadFile = File(...)):
    """Generate a plain-English summary of a DXF drawing.

    Returns a structured summary with headline, sections, and
    key statistics — no CAD knowledge required to understand.
    """
    with otel_span("api.v1.summary"):
        context = _load_context(file)
        result = summarize_drawing(context)

        return result.model_dump()


# ---------------------------------------------------------------------------
# POST /api/v1/rfi
# ---------------------------------------------------------------------------


@router.post("/rfi")
async def rfi_check(file: UploadFile = File(...)):
    """Generate RFI (Request for Information) report for a DXF file.

    Analyzes the drawing for common construction ambiguities:
    missing dimensions, unclear references, symbols without legends,
    and other items that would trigger RFIs from contractors.
    """
    with otel_span("api.v1.rfi"):
        context = _load_context(file)
        report = generate_rfi(context)

        return report.model_dump()
