"""CAD domain schemas: entities, layers, and drawing context."""

from __future__ import annotations

from enum import IntEnum, StrEnum
from functools import cached_property
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field, field_validator

if TYPE_CHECKING:
    from ..core.entity_index import EntityIndex


class EntityType(StrEnum):
    """Supported entity types."""

    LINE = "LINE"
    LWPOLYLINE = "LWPOLYLINE"
    TEXT = "TEXT"
    MTEXT = "MTEXT"
    INSERT = "INSERT"
    # V2 types — structural drawings
    CIRCLE = "CIRCLE"
    ARC = "ARC"
    DIMENSION = "DIMENSION"
    HATCH = "HATCH"
    SPLINE = "SPLINE"
    POLYLINE = "POLYLINE"
    ELLIPSE = "ELLIPSE"
    SOLID = "SOLID"
    LEADER = "LEADER"


class DrawingUnit(IntEnum):
    """DXF ``$INSUNITS`` values defined by the AutoCAD file format."""

    UNITLESS = 0
    INCHES = 1
    FEET = 2
    MILES = 3
    MILLIMETERS = 4
    CENTIMETERS = 5
    METERS = 6
    KILOMETERS = 7
    MICROINCHES = 8
    MILS = 9
    YARDS = 10
    ANGSTROMS = 11
    NANOMETERS = 12
    MICRONS = 13
    DECIMETERS = 14
    DECAMETERS = 15
    HECTOMETERS = 16
    GIGAMETERS = 17
    ASTRONOMICAL_UNITS = 18
    LIGHT_YEARS = 19
    PARSECS = 20
    US_SURVEY_FEET = 21
    US_SURVEY_INCHES = 22
    US_SURVEY_YARDS = 23
    US_SURVEY_MILES = 24


class CRSSource(StrEnum):
    """Authority used to georeference a drawing."""

    CALLER = "caller"
    PRJ = "prj"
    DXF_GEODATA = "dxf_geodata"


class DrawingCRS(BaseModel):
    """Resolved coordinate reference system and optional CAD-to-CRS transform."""

    definition: str = Field(description="Canonical authority code or WKT accepted by pyproj.")
    name: str
    source: CRSSource
    drawing_to_crs_matrix: tuple[float, ...] | None = Field(
        default=None,
        min_length=16,
        max_length=16,
        description="Row-major DXF GEODATA transform from drawing WCS into CRS coordinates.",
    )


class Point2D(BaseModel):
    """Planar coordinate with optional source elevation.

    Planar consumers use ``x`` and ``y``. Readers preserve ``z`` when the
    source entity exposes an elevation so civil and structural workflows do
    not silently flatten the drawing.
    """

    x: float
    y: float
    z: float | None = None


class GeometryKind(StrEnum):
    """Normalized planar geometry families exposed to downstream consumers."""

    POINT = "point"
    LINE = "line"
    POLYLINE = "polyline"
    POLYGON = "polygon"
    CIRCLE = "circle"
    ARC = "arc"
    ELLIPSE = "ellipse"
    SPLINE = "spline"


class EntityGeometry(BaseModel):
    """Typed geometry carried by an entity independently of open DXF metadata."""

    kind: GeometryKind
    points: list[Point2D] = Field(default_factory=list)
    closed: bool = False
    radius: float | None = Field(default=None, ge=0.0)
    start_angle: float | None = None
    end_angle: float | None = None
    major_axis: tuple[float, float, float] | None = None
    ratio: float | None = Field(default=None, gt=0.0)


class TextProvenance(StrEnum):
    """Source of text data, ordered by trust (highest first)."""

    NATIVE_CAD_TEXT = "native_cad_text"
    BLOCK_ATTRIBUTE_TEXT = "block_attribute_text"
    VECTOR_OUTLINE_TEXT = "vector_outline_text"
    RASTER_OCR_TEXT = "raster_ocr_text"


class TextGeometry(BaseModel):
    """Text rendering geometry extracted from native CAD entities."""

    height: float | None = None
    rotation: float = Field(default=0.0, description="Rotation in degrees [0, 360)")
    halign: int = Field(default=0, description="Horizontal alignment (0=left,1=center,2=right)")
    valign: int = Field(
        default=0, description="Vertical alignment (0=baseline,1=bottom,2=mid,3=top)"
    )
    width_factor: float = Field(default=1.0, description="Character width scale factor")
    oblique: float = Field(default=0.0, description="Oblique angle in degrees")
    attachment_point: int | None = Field(
        default=None, description="MTEXT attachment point (1-9, top-left to bottom-right)"
    )
    char_height: float | None = Field(
        default=None, description="MTEXT character height (overrides height if set)"
    )
    provenance: TextProvenance = TextProvenance.NATIVE_CAD_TEXT
    confidence_position: float = Field(
        default=1.0, description="Positional confidence [0-1], 1.0 for native CAD"
    )
    confidence_rotation: float = Field(
        default=1.0, description="Rotation confidence [0-1], 1.0 for native CAD"
    )
    confidence_content: float = Field(
        default=1.0, description="Text content confidence [0-1], 1.0 for native CAD"
    )

    @field_validator("rotation", mode="before")
    @classmethod
    def _normalize_rotation(cls, v: float) -> float:
        return v % 360.0

    @property
    def effective_height(self) -> float | None:
        """Return char_height (MTEXT) if set, else height (TEXT)."""
        return self.char_height if self.char_height is not None else self.height

    @property
    def is_high_trust(self) -> bool:
        """True if provenance is native CAD or block attribute text."""
        return self.provenance in (
            TextProvenance.NATIVE_CAD_TEXT,
            TextProvenance.BLOCK_ATTRIBUTE_TEXT,
        )

    @classmethod
    def for_provenance(cls, provenance: TextProvenance, **overrides: Any) -> TextGeometry:
        """Factory with default confidence for a given provenance.

        Usage for future OCR/vector modules:
            tg = TextGeometry.for_provenance(TextProvenance.RASTER_OCR_TEXT, height=12.0)
        """
        defaults = TEXT_PROVENANCE_DEFAULTS[provenance]
        kwargs: dict[str, Any] = {
            "provenance": provenance,
            "confidence_position": defaults["position"],
            "confidence_rotation": defaults["rotation"],
            "confidence_content": defaults["content"],
        }
        kwargs.update(overrides)
        return cls(**kwargs)


# Trust hierarchy ordering — lower index = higher trust
TEXT_PROVENANCE_TRUST_ORDER: list[TextProvenance] = [
    TextProvenance.NATIVE_CAD_TEXT,
    TextProvenance.BLOCK_ATTRIBUTE_TEXT,
    TextProvenance.VECTOR_OUTLINE_TEXT,
    TextProvenance.RASTER_OCR_TEXT,
]

# Default confidence by provenance
TEXT_PROVENANCE_DEFAULTS: dict[TextProvenance, dict[str, float]] = {
    TextProvenance.NATIVE_CAD_TEXT: {
        "position": 1.0,
        "rotation": 1.0,
        "content": 1.0,
    },
    TextProvenance.BLOCK_ATTRIBUTE_TEXT: {
        "position": 0.95,
        "rotation": 0.95,
        "content": 1.0,
    },
    TextProvenance.VECTOR_OUTLINE_TEXT: {
        "position": 0.6,
        "rotation": 0.5,
        "content": 0.7,
    },
    TextProvenance.RASTER_OCR_TEXT: {
        "position": 0.3,
        "rotation": 0.2,
        "content": 0.5,
    },
}

_AVG_CHAR_WIDTH_RATIO = 0.6
_APPROX_LINE_SPACING = 1.2


def compute_approx_text_bbox(
    text: str,
    tg: TextGeometry,
    *,
    mtext_width: float | None = None,
) -> tuple[Point2D, Point2D] | None:
    """Approximate text bbox in local space (pre-rotation). Returns (min, max) corners."""
    h = tg.effective_height
    if h is None or not text:
        return None
    if mtext_width and mtext_width > 0:
        w = mtext_width
        total_h = h * max(len(text.split("\n")), 1) * _APPROX_LINE_SPACING
    else:
        w = h * len(text) * tg.width_factor * _AVG_CHAR_WIDTH_RATIO
        total_h = h
    return (Point2D(x=0.0, y=0.0), Point2D(x=w, y=total_h))


class EntityRef(BaseModel):
    """Reference to a DXF entity with identity and location context."""

    handle: str = Field(description="DXF entity handle (unique within the drawing)")
    entity_type: EntityType
    layer: str
    space: str = Field(default="Model", description="Space: 'Model' or layout name")
    insert_point: Point2D | None = None
    geometry: EntityGeometry | None = Field(
        default=None,
        description="Normalized typed geometry; attributes remains for open-ended DXF metadata.",
    )
    text_content: str | None = None
    block_name: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    text_geometry: TextGeometry | None = None

    @property
    def world_insert_point(self) -> Point2D | None:
        """Return the anchor in the world coordinate system used by the viewer."""
        if world := self.attributes.get("world_insert"):
            return Point2D(x=world[0], y=world[1], z=world[2])
        return self.insert_point


class LayerRule(BaseModel):
    """Rule associated with a drawing layer."""

    name: str
    protected: bool = False
    visible: bool = True
    frozen: bool = False
    locked: bool = False
    color: int | None = None


class LayoutInfo(BaseModel):
    """Metadata about a DXF layout (paper space tab)."""

    name: str
    entity_count: int = 0


class LoadWarning(BaseModel):
    """Warning generated during DXF loading."""

    code: str
    message: str
    severity: str = "info"  # "info" | "warning" | "error"
    details: dict[str, Any] = Field(default_factory=dict)


class DrawingContext(BaseModel):
    """Normalized context model for a loaded DXF drawing."""

    file_path: str
    drawing_unit: DrawingUnit = Field(
        default=DrawingUnit.UNITLESS,
        description="Drawing coordinate unit from the DXF $INSUNITS header.",
    )
    crs: DrawingCRS | None = Field(
        default=None,
        description="Resolved geospatial reference; None means drawing-local coordinates only.",
    )
    entities: list[EntityRef] = Field(default_factory=list)
    layers: list[LayerRule] = Field(default_factory=list)
    blocks: list[str] = Field(default_factory=list)
    layouts: list[LayoutInfo] = Field(default_factory=list)
    unsupported_entity_types: list[str] = Field(default_factory=list)
    load_warnings: list[LoadWarning] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @cached_property
    def index(self) -> EntityIndex:
        """Lazily build and cache an EntityIndex for this context.

        Avoids redundant O(n) R-tree rebuilds when multiple consumers
        (validators, compliance, health checker, etc.) need spatial queries
        on the same DrawingContext within a single request.
        """
        from ..core.entity_index import EntityIndex as _EntityIndex

        return _EntityIndex(self)

    @property
    def entity_count(self) -> int:
        return len(self.entities)

    def get_entity_by_handle(self, handle: str) -> EntityRef | None:
        for entity in self.entities:
            if entity.handle == handle:
                return entity
        return None

    def get_protected_layers(self, configured: list[str] | None = None) -> list[str]:
        """Apply the current name policy while always retaining native DXF locks."""
        if configured is None:
            return [layer.name for layer in self.layers if layer.protected or layer.locked]
        named = {name.upper() for name in configured}
        locked = [
            layer.name for layer in self.layers if layer.locked and layer.name.upper() not in named
        ]
        return [*configured, *locked]
