"""Schemas shared by the stdio host and its disposable drawing workers."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .mcp_workspace import Source

PROTOCOL = "2025-11-25"
PAGE = 16 * 1024
MAX_REPORT = 4 * 1024**2
MAX_CACHED = 4
MAX_SECONDS = 60
Identifier = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class Request(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Capabilities(Request):
    """Show qualified protocol, read-only operations and limits."""


class ListSources(Request):
    """List host-approved source names, IDs and digests. Follow next_offset."""

    offset: int = Field(default=0, ge=0, le=64)
    limit: int = Field(default=16, ge=1, le=16)


class ReadReport(Request):
    """Read a captured JSON report page. Join chunks in order and verify the digest."""

    report_id: Identifier
    page: int = Field(ge=0, lt=MAX_REPORT // PAGE)


class Operation(Request):
    def inputs(self) -> dict[str, str]:
        raise NotImplementedError


class Analyze(Operation):
    """Summarize a DXF, including its rooms, layers and supported area units."""

    drawing: Identifier

    def inputs(self) -> dict[str, str]:
        return {"drawing": self.drawing}


TOOLS: dict[str, type[Request]] = {
    "capabilities": Capabilities,
    "list_sources": ListSources,
    "read_report": ReadReport,
    "analyze": Analyze,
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
