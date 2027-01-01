"""Native dimension dependency evidence and verified edit receipts."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Relation = Literal["linked", "detached", "ambiguous", "broken", "unsupported", "mapped"]

Impact = Literal["linked", "affected", "deleted", "unrelated", "unknown"]


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Endpoint(Evidence):
    handle: str = Field(pattern=r"^[A-F0-9]+$")
    endpoint: Literal["start", "end", "center"]


class ArcCenter(Evidence):
    """The native center snap and the limits of the measured counterclockwise arc."""

    handle: str = Field(pattern=r"^[A-F0-9]+$")
    endpoint: Literal["center"] = "center"
    start_angle: float
    end_angle: float

    @property
    def sweep(self) -> float:
        return (self.end_angle - self.start_angle) % 360


class PolylineEndpoint(Evidence):
    """The named DXF edge, including the closing edge on a closed polyline."""

    handle: str = Field(pattern=r"^[A-F0-9]+$")
    endpoint: Literal["start", "end"]
    edge: int = Field(ge=1)
    vertex_count: int = Field(ge=2)
    closed: bool


class ClassicEndpoint(PolylineEndpoint):
    """Both ends of a classic edge are individually named DXF objects."""

    start_vertex: str = Field(pattern=r"^[A-F0-9]+$")
    end_vertex: str = Field(pattern=r"^[A-F0-9]+$")

    @property
    def vertex(self) -> str:
        return self.start_vertex if self.endpoint == "start" else self.end_vertex


NativePick = Endpoint | ArcCenter | PolylineEndpoint | ClassicEndpoint


class MappingChoice(Evidence):
    layout: str
    dimension: str
    points: tuple[Endpoint, Endpoint]


class ReviewerMapping(Evidence):
    source_sha256: str
    choices: list[MappingChoice] = Field(min_length=1)


class Association(Evidence):
    handle: str
    flags: int | None
    snaps: list[int]
    sources: list[str]
    issues: list[str]
    endpoints: list[NativePick]


class DimensionRow(Evidence):
    layout: str
    handle: str
    layer: str
    kind: str
    style: str
    precision: int | None
    unit_format: int | None
    scale: float | None
    text: str
    graphics: str | None
    definition_points: dict[str, tuple[float, float, float]]
    associations: list[Association]
    reviewer: MappingChoice | None
    sources: list[str]
    changed_sources: list[str]
    relation: Relation
    impact: Impact
    review: list[str]

    @property
    def source_summary(self) -> str:
        sources = ", ".join(self.sources) or "none"
        edges = [
            f"{pick.handle} edge {pick.edge} {pick.endpoint}"
            + (f" (vertex {pick.vertex})" if isinstance(pick, ClassicEndpoint) else "")
            for link in self.associations
            for pick in link.endpoints
            if isinstance(pick, PolylineEndpoint)
        ]
        arcs = [
            f"ARC {pick.handle} from {pick.start_angle:g}° to {pick.end_angle:g}°"
            for link in self.associations
            for pick in link.endpoints
            if isinstance(pick, ArcCenter)
        ]
        return " · ".join([sources, *edges, *arcs])


class DimensionReport(Evidence):
    version: Literal[1] = 1
    source_sha256: str
    units: str
    edited: list[str]
    deleted: list[str]
    dimensions: list[DimensionRow]
    unassigned_associations: list[str]


class DimensionUpdate(Evidence):
    """A regenerated native measurement and the graphics we expect to reopen."""

    handle: str
    layout: str
    kind: str
    layer: str
    association: str
    endpoints: list[NativePick]
    flags: int
    snaps: list[int]
    definition_points: dict[str, tuple[float, float, float]]
    measurement_unit: Literal["degrees", "drawing"] = "drawing"
    points: list[tuple[float, float, float]]
    anchor: tuple[float, float, float]
    angle: float
    graphics: str
    style: str
    precision: int | None
    unit_format: int | None
    scale: float | None
    text: str
    labels: list[str]
    before: float
    after: float


class DimensionReceipt(Evidence):
    """The native dependencies regenerated in one published edit."""

    version: Literal[1] = 1
    source_sha256: str
    output_sha256: str
    drivers: list[str] = Field(min_length=1)
    dimension_updates: list[DimensionUpdate] = Field(min_length=1)
