"""Schemas shared by the stdio host and its disposable drawing workers."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .mcp_workspace import Source

PROTOCOL = "2025-11-25"
MODERN_PROTOCOL = "2026-07-28"
PAGE = 16 * 1024
MAX_REPORT = 4 * 1024**2
MAX_CACHED = 4
MAX_SECONDS = 60
Identifier = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class Request(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Capabilities(Request):
    """Show qualified protocol, available operations and limits."""


class ListSources(Request):
    """List host-approved source names, IDs and digests. Follow next_offset."""

    offset: int = Field(default=0, ge=0, le=64)
    limit: int = Field(default=16, ge=1, le=16)


class ReadReport(Request):
    """Read a captured JSON report page. Join chunks in order and verify the digest."""

    report_id: Identifier
    page: int = Field(ge=0, lt=MAX_REPORT // PAGE)


class SaveAs(Request):
    """Ask the host to save a ready redline DXF or pending takeoff ZIP to its fixed destination."""

    report_id: Identifier


class Operation(Request):
    def inputs(self) -> dict[str, str]:
        raise NotImplementedError


class Analyze(Operation):
    """Summarize a DXF, including its rooms, layers and supported area units."""

    drawing: Identifier

    def inputs(self) -> dict[str, str]:
        return {"drawing": self.drawing}


Unit = Literal["in", "ft", "yd", "mm", "cm", "m"]
Point = Annotated[list[float], Field(min_length=2, max_length=2)]
Ring = Annotated[list[Point], Field(min_length=3, max_length=256)]
Handle = Annotated[str, Field(pattern=r"^[A-Fa-f0-9]{1,16}$")]


class Pair(Operation):
    before: Identifier
    after: Identifier

    def inputs(self) -> dict[str, str]:
        return {"before": self.before, "after": self.after}


class MatchSheets(Pair):
    """Pair layouts or pages. To resume, give the saved JSON source ID."""

    resume: Identifier | None = None

    def inputs(self) -> dict[str, str]:
        files = super().inputs()
        if self.resume:
            files["resume"] = self.resume
        return files


class CompareTakeoff(Pair):
    """Compare model-space DXF quantities in the chosen unit. Inspect exclusions and nulls."""

    unit: Unit
    join_mm: float = Field(default=0.5, ge=0)


class PdfMeasure(Operation):
    """Measure displayed PDF points with approved calibration JSON. Page numbers start at 1."""

    pdf: Identifier
    calibration: Identifier
    page: int = Field(ge=1)
    unit: Unit
    kind: Literal["length", "path", "area"]
    vertices: list[Point] = Field(min_length=2, max_length=1024)
    openings: list[Ring] = Field(default_factory=list, max_length=16)

    def inputs(self) -> dict[str, str]:
        return {"pdf": self.pdf, "calibration": self.calibration}


class ReviewRedline(Operation):
    """Preview one PDF comment against a native DXF. Use its page and annotation slot."""

    pdf: Identifier
    drawing: Identifier
    page: int = Field(ge=1)
    slot: int = Field(ge=1)
    handle: Handle | None = None
    registered_handle: Handle | None = None
    registration: Identifier | None = None

    def inputs(self) -> dict[str, str]:
        files = {"pdf": self.pdf, "drawing": self.drawing}
        if self.registration:
            files["registration"] = self.registration
        return files


class IfcInventory(Operation):
    """Read one approved IFC4 model. Review the source, units and excluded elements."""

    model: Identifier

    def inputs(self) -> dict[str, str]:
        return {"model": self.model}


class IfcFederate(Operation):
    """Preview moving-to-reference bounds. Only the host can confirm the alignment ID."""

    reference: Identifier
    moving: Identifier
    frame: Literal["shared"] | Annotated[list[float], Field(min_length=12, max_length=12)]

    def inputs(self) -> dict[str, str]:
        return {"reference": self.reference, "moving": self.moving}


IfcClass = Annotated[str, Field(pattern=r"^Ifc[A-Za-z0-9]+$", max_length=128)]


class IfcClashes(IfcFederate):
    """Check IFC4 solids after host alignment. Distances in metres. Null totals require review."""

    clearance_m: float = Field(default=0, ge=0)
    contact_m: float = Field(default=1e-6, ge=1e-7)
    touch_policy: Literal["allow", "flag"] = "flag"
    classes: list[IfcClass] | None = Field(default=None, min_length=2, max_length=2)


IFC_TOOLS: dict[str, type[Operation]] = {
    "ifc_inventory": IfcInventory,
    "ifc_federate": IfcFederate,
    "ifc_clashes": IfcClashes,
}


TOOLS: dict[str, type[Request]] = {
    "capabilities": Capabilities,
    "list_sources": ListSources,
    "read_report": ReadReport,
    "analyze": Analyze,
    "match_sheets": MatchSheets,
    "compare_takeoff": CompareTakeoff,
    "pdf_measure": PdfMeasure,
    "review_redline": ReviewRedline,
}


class Artifact(BaseModel):
    report_id: str
    sha256: str
    byte_length: int
    pages: int
    media_type: Literal["application/json"] = "application/json"


class Result(BaseModel):
    schema_version: Literal[1] = 1
    operation: str
    sources: list[Source]
    status: Literal["complete", "partial", "review", "rejected", "unavailable"]
    value: dict | None = None
    reason: str | None = None
    warnings: list[str] = Field(default_factory=list)
    artifact: Artifact | None = None
    chunk: str | None = None
    next_offset: int | None = None
