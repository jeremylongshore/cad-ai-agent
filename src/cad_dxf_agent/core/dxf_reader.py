"""DXF file reader — loads model space and layout entities into DrawingContext."""

from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any, cast

import ezdxf
from ezdxf.entities import Insert, Polyline, Spline, Text
from ezdxf.layouts import Layout
from ezdxf.lldxf.const import (
    POLYLINE_CURVE_FIT_VERTICES_ADDED,
    POLYLINE_SPLINE_FIT_VERTICES_ADDED,
    VTX_3D_POLYLINE_VERTEX,
    DXFStructureError,
)
from ezdxf.math import Vec3

from ..models.cad_schema import (
    DrawingContext,
    EntityGeometry,
    EntityRef,
    EntityType,
    GeometryKind,
    LayerRule,
    LayoutInfo,
    LoadWarning,
    Point2D,
    TextGeometry,
    TextProvenance,
)
from ..otel import get_tracer
from ..settings import settings
from .block_quantities import grid_data
from .crs import resolve_drawing_crs, validate_crs_units
from .pdf_classifier import PDF_IMPORT_SCOPE_KEY
from .units import drawing_unit_from_document

logger = logging.getLogger(__name__)
tracer = get_tracer(__name__)

SUPPORTED_TYPES = {t.value for t in EntityType}


def _elevation(value: Any, default: float | None = None) -> float | None:
    """Return a numeric Z value from a DXF scalar/vector elevation."""
    if value is None:
        return default
    candidate = getattr(value, "z", value)
    try:
        return float(candidate)
    except (TypeError, ValueError):
        return default


def _point(value: Any, *, z: float | None = None) -> Point2D:
    """Build a planar point while preserving an available source Z."""
    if hasattr(value, "x") and hasattr(value, "y"):
        x = float(value.x)
        y = float(value.y)
        source_z = getattr(value, "z", None)
    else:
        x = float(value[0])
        y = float(value[1])
        source_z = value[2] if len(value) > 2 else None
    return Point2D(x=x, y=y, z=z if z is not None else _elevation(source_z))


def _coordinates(point: Point2D) -> tuple[float, float]:
    """Return the historical XY tuple used by open-ended attributes."""
    return (point.x, point.y)


def _store_vertices(attributes: dict[str, Any], points: list[Point2D]) -> None:
    """Store backward-compatible XY tuples plus optional typed elevations."""
    attributes["vertices"] = [_coordinates(point) for point in points]
    if any(point.z is not None for point in points):
        attributes["vertex_elevations"] = [point.z for point in points]


def load_dxf(file_path: str | Path, *, crs: Any | None = None) -> DrawingContext:
    """Load a DXF file and build a normalized DrawingContext.

    Loads model space and all named layouts (paper spaces).
    Only supported V1 entity types are indexed.
    Unsupported entity types are recorded but skipped.
    """
    with tracer.start_as_current_span("cad.load_dxf") as span:
        file_path = Path(file_path)
        if not file_path.exists():
            raise FileNotFoundError(f"DXF file not found: {file_path}")

        span.set_attribute("cad.file.name", file_path.name)

        try:
            doc = ezdxf.readfile(str(file_path))
        except AttributeError as exc:
            # ezdxf can raise this when a legacy VIEWPORT is missing its MVIEW data.
            raise DXFStructureError("Unable to decode DXF entity data") from exc
        resolved_crs = resolve_drawing_crs(doc, file_path, crs)
        drawing_unit = drawing_unit_from_document(doc)
        validate_crs_units(resolved_crs, drawing_unit)

        entities: list[EntityRef] = []
        unsupported: set[str] = set()
        blocks: list[str] = [block.name for block in doc.blocks if not block.name.startswith("*")]

        # Parse model space
        msp = doc.modelspace()
        for entity in msp:
            dxf_type = entity.dxftype()
            if dxf_type not in SUPPORTED_TYPES:
                unsupported.add(dxf_type)
                continue
            ref = _parse_entity(entity, dxf_type, space="Model")
            if ref is not None:
                entities.append(ref)

        model_count = len(entities)

        # Parse paper space layouts
        layout_infos: list[LayoutInfo] = [
            LayoutInfo(name="Model", entity_count=model_count),
        ]

        for layout in doc.layouts:
            name = layout.name
            if name == "Model":
                continue
            layout_entity_count = 0
            for entity in layout:
                dxf_type = entity.dxftype()
                if dxf_type not in SUPPORTED_TYPES:
                    unsupported.add(dxf_type)
                    continue
                ref = _parse_entity(entity, dxf_type, space=name)
                if ref is not None:
                    entities.append(ref)
                    layout_entity_count += 1
            layout_infos.append(LayoutInfo(name=name, entity_count=layout_entity_count))

        layers = _build_layer_rules(doc)

        if unsupported:
            logger.info(
                "Skipped unsupported entity types: %s",
                ", ".join(sorted(unsupported)),
            )

        # Generate load-time warnings
        warnings = _generate_load_warnings(entities, layers, sorted(unsupported))

        ctx = DrawingContext(
            file_path=str(file_path),
            drawing_unit=drawing_unit,
            crs=resolved_crs,
            entities=entities,
            layers=layers,
            blocks=blocks,
            layouts=layout_infos,
            unsupported_entity_types=sorted(unsupported),
            load_warnings=warnings,
            metadata={
                "dxf_version": doc.dxfversion,
                "encoding": doc.encoding,
                "insunits": doc.header.get("$INSUNITS", 0),
                "unit_name": drawing_unit.name.lower(),
                "crs": resolved_crs.definition if resolved_crs is not None else None,
                "crs_source": resolved_crs.source.value if resolved_crs is not None else None,
            },
        )

        scope = doc.ezdxf_metadata().get(PDF_IMPORT_SCOPE_KEY)
        if scope:
            ctx.metadata["pdf_import_scope"] = scope

        span.set_attribute("cad.entities.count", len(entities))
        span.set_attribute("cad.layers.count", len(layers))
        span.set_attribute("cad.layouts.count", len(layout_infos))

        return ctx


def read_entity_ref(doc: ezdxf.document.Drawing, handle: str | None) -> EntityRef | None:
    """Read one entity's current native state, including its owning layout."""
    if not handle:
        return None
    entity = doc.entitydb.get(handle)
    if not isinstance(entity, ezdxf.entities.DXFGraphic) or not entity.is_alive:
        return None
    dxf_type = entity.dxftype()
    if dxf_type not in SUPPORTED_TYPES:
        return None
    layout = entity.get_layout()
    if not isinstance(layout, Layout):
        return None
    return _parse_entity(entity, dxf_type, space=layout.name)


def _parse_entity(
    entity: ezdxf.entities.DXFGraphic,
    dxf_type: str,
    space: str = "Model",
) -> EntityRef | None:
    """Parse a single DXF entity into an EntityRef."""
    handle = entity.dxf.handle
    layer = entity.dxf.layer

    insert_point = None
    text_content = None
    block_name = None
    text_geometry = None

    attributes: dict[str, Any] = {}

    if dxf_type == "LINE":
        start = entity.dxf.start
        insert_point = _point(start)
        end = entity.dxf.end
        end_point = _point(end)
        attributes["end_point"] = _coordinates(end_point)
        if end_point.z is not None:
            attributes["end_z"] = end_point.z
    elif dxf_type == "LWPOLYLINE":
        if entity.dxf.extrusion != (0, 0, 1):
            attributes["lwpolyline_normal"] = tuple(entity.dxf.extrusion)
        points = list(entity.get_points(format="xyb"))  # type: ignore[attr-defined]
        elevation = _elevation(entity.dxf.get("elevation", None))
        if points:
            vertices = [_point(p[:2], z=elevation) for p in points]
            bulges = [float(p[2]) for p in points]
            if any(bulges):
                attributes["bulges"] = bulges
            insert_point = vertices[0]
            _store_vertices(attributes, vertices)
            attributes["is_closed"] = entity.closed  # type: ignore[attr-defined]
    elif dxf_type == "TEXT":
        insert = entity.dxf.insert
        insert_point = _point(insert)
        if entity.dxf.extrusion != (0, 0, 1):
            attributes["world_insert"] = tuple(entity.ocs().to_wcs(insert))
        if entity.dxf.get("halign", 0) or entity.dxf.get("valign", 0):
            _, anchor, end = cast(Text, entity).get_placement()
            if end is not None:
                anchor = anchor.lerp(end)  # FIT and ALIGNED use two baseline points.
            attributes["room_label_anchor"] = tuple(entity.ocs().to_wcs(anchor))
        text_content = entity.dxf.text
        text_geometry = _extract_text_geometry(entity)
    elif dxf_type == "MTEXT":
        insert = entity.dxf.insert
        insert_point = _point(insert)
        text_content = entity.plain_text()  # type: ignore[attr-defined]
        text_geometry = _extract_mtext_geometry(entity)
        mtext_width = entity.dxf.get("width", None)
        if mtext_width is not None and mtext_width > 0:
            attributes["mtext_width"] = mtext_width
    elif dxf_type == "INSERT":
        insert = entity.dxf.insert
        insert_point = _point(insert)
        block_name = entity.dxf.name
        if entity.dxf.extrusion != (0, 0, 1):
            attributes["world_insert"] = tuple(entity.ocs().to_wcs(insert))
        instances = entity.mcount  # type: ignore[attr-defined]
        if instances > 1:
            attributes["insert_count"] = instances
        if instances > 1 or entity.dxf.extrusion != (0, 0, 1):
            attributes["insert_grid"] = grid_data(cast(Insert, entity))
        insert_xscale = entity.dxf.get("xscale", 1.0)
        insert_yscale = entity.dxf.get("yscale", 1.0)
        insert_rotation = _normalize_rotation(entity.dxf.get("rotation", 0.0))
        attributes["insert_xscale"] = insert_xscale
        attributes["insert_yscale"] = insert_yscale
        attributes["insert_rotation"] = insert_rotation
        # Extract ATTRIB text with geometry.
        # NOTE: text_content/text_geometry use the first ATTRIB only;
        # all ATTRIBs are stored in attributes["attribs"] for full access.
        try:
            attribs = list(entity.attribs)  # type: ignore[attr-defined]
            if attribs:
                attrib_data: dict[str, dict[str, Any]] = {}
                for attrib in attribs:
                    tag = attrib.dxf.tag
                    if tag in attrib_data and attrib_data[tag]["text"] != attrib.dxf.text:
                        attributes.setdefault("conflicting_attrib_tags", []).append(tag)
                    attrib_data[tag] = {
                        "text": attrib.dxf.text,
                        "height": attrib.dxf.get("height", None),
                        "rotation": attrib.dxf.get("rotation", 0.0),
                    }
                    try:
                        ai = attrib.dxf.insert
                        attrib_data[tag]["insert"] = _point(ai).model_dump(exclude_none=True)
                    except Exception as e:
                        logger.debug("INSERT %s: attrib insert read failed: %s", handle, e)
                if attrib_data:
                    attributes["attribs"] = attrib_data
                    first = next(iter(attrib_data.values()))
                    text_content = first["text"]
                    # ATTRIB height already reflects INSERT scale in DXF
                    text_geometry = TextGeometry(
                        height=first.get("height"),
                        rotation=_normalize_rotation(first.get("rotation", 0.0)),
                        provenance=TextProvenance.BLOCK_ATTRIBUTE_TEXT,
                        confidence_position=0.95,
                        confidence_rotation=0.95,
                    )
        except AttributeError:
            logger.debug("INSERT %s: entity has no attribs attribute", handle)
        except Exception:
            logger.warning(
                "INSERT %s: unexpected error in attrib extraction", handle, exc_info=True
            )
    elif dxf_type == "CIRCLE":
        center = entity.dxf.center
        insert_point = _point(center)
        attributes["radius"] = entity.dxf.radius
    elif dxf_type == "ARC":
        center = entity.dxf.center
        insert_point = _point(center)
        attributes["radius"] = entity.dxf.radius
        attributes["start_angle"] = entity.dxf.start_angle
        attributes["end_angle"] = entity.dxf.end_angle
    elif dxf_type == "ELLIPSE":
        center = entity.dxf.center
        insert_point = _point(center)
        attributes["ratio"] = entity.dxf.ratio
        attributes["start_param"] = entity.dxf.start_param
        attributes["end_param"] = entity.dxf.end_param
        major = entity.dxf.major_axis
        attributes["major_axis"] = (major.x, major.y, major.z)
    elif dxf_type == "DIMENSION":
        # Override text or measured value
        text_content = entity.dxf.get("text", "") or ""  # type: ignore[assignment]
        try:
            insert = entity.dxf.insert
            insert_point = _point(insert)
        except Exception:
            # Some dimension subtypes lack an insert; fall back to defpoint
            try:
                defpoint = entity.dxf.defpoint
                insert_point = _point(defpoint)
            except Exception:
                logger.debug("DIMENSION %s: no insert or defpoint", handle)
    elif dxf_type == "HATCH":
        boundary_vertices: list[tuple[float, float]] = []
        try:
            elevation = _elevation(entity.dxf.get("elevation", None))
            if elevation is not None:
                insert_point = Point2D(x=0.0, y=0.0, z=elevation)
        except Exception:
            logger.debug("HATCH %s: elevation read failed", handle)
        # Boundary geometry is independent of elevation and is the better
        # planar location signal, so always inspect it when available.
        try:
            paths = entity.paths  # type: ignore[attr-defined]
            if paths:
                for path in paths:
                    for vertex in getattr(path, "vertices", []):
                        boundary_vertices.append((vertex[0], vertex[1]))
                if boundary_vertices:
                    insert_point = Point2D(
                        x=sum(v[0] for v in boundary_vertices) / len(boundary_vertices),
                        y=sum(v[1] for v in boundary_vertices) / len(boundary_vertices),
                        z=elevation,
                    )
        except Exception:
            logger.debug("HATCH %s: centroid computation failed", handle)
        if boundary_vertices:
            _store_vertices(
                attributes,
                [Point2D(x=x, y=y, z=elevation) for x, y in boundary_vertices],
            )
            attributes["is_closed"] = True
    elif dxf_type == "SPLINE":
        try:
            spline = cast(Spline, entity)
            control_points = list(spline.control_points)
            if control_points:
                parsed_points = [_point(cp) for cp in control_points]
                insert_point = parsed_points[0]
                _store_vertices(attributes, parsed_points)
                attributes.update(
                    spline_degree=spline.dxf.degree,
                    spline_flags=spline.dxf.flags,
                    spline_knots=list(spline.knots),
                    spline_weights=list(spline.weights),
                )
        except Exception:
            logger.debug("SPLINE %s: control point read failed", handle)
    elif dxf_type == "POLYLINE":
        try:
            insert_point = _read_classic_polyline(cast(Polyline, entity), attributes)
        except Exception:
            logger.debug("POLYLINE %s: vertex read failed", handle)
    elif dxf_type == "MLEADER":
        try:
            ctx = entity.context  # type: ignore[attr-defined]
            if hasattr(ctx, "mtext") and ctx.mtext:
                text_content = ctx.mtext.default_content
                insert_point = _point(ctx.mtext.insert)
        except Exception:
            logger.debug("MLEADER %s: context read failed", handle)
    elif dxf_type == "LEADER":
        try:
            vertices = list(entity.vertices)  # type: ignore[attr-defined]
            if vertices:
                parsed_points = [_point(v) for v in vertices]
                insert_point = parsed_points[0]
                _store_vertices(attributes, parsed_points)
        except Exception:
            logger.debug("LEADER %s: vertex read failed", handle)
    elif dxf_type == "SOLID":
        try:
            solid_vertices = [
                getattr(entity.dxf, name) for name in ("vtx0", "vtx1", "vtx2", "vtx3")
            ]
            parsed_points = [_point(v) for v in solid_vertices]
            insert_point = parsed_points[0]
            _store_vertices(attributes, parsed_points)
            attributes["is_closed"] = True
        except Exception:
            logger.debug("SOLID %s: vtx0 read failed", handle)

    # Retain the original measurement geometry; selection uses the native plane and world anchor.
    if dxf_type in {"ARC", "CIRCLE", "ELLIPSE"} and entity.dxf.extrusion != (0, 0, 1):
        attributes["curve_normal"] = tuple(entity.dxf.extrusion)
    if insert_point is not None:
        if dxf_type == "DIMENSION":
            anchor = (
                entity.ocs().to_wcs(entity.dxf.insert)
                if entity.dxf.hasattr("insert")
                else entity.dxf.defpoint
            )
            attributes["world_insert"] = tuple(anchor)
        elif dxf_type in {"ARC", "CIRCLE", "LWPOLYLINE", "SOLID", "HATCH"} and (
            entity.dxf.extrusion != (0, 0, 1)
        ):
            attributes["world_insert"] = tuple(
                entity.ocs().to_wcs(Vec3(insert_point.x, insert_point.y, insert_point.z or 0))
            )

    return EntityRef(
        handle=handle,
        entity_type=EntityType(dxf_type),
        layer=layer,
        space=space,
        insert_point=insert_point,
        geometry=_build_entity_geometry(dxf_type, insert_point, attributes),
        text_content=text_content,
        block_name=block_name,
        attributes=attributes,
        text_geometry=text_geometry,
    )


def _read_classic_polyline(entity: Polyline, attributes: dict[str, Any]) -> Point2D | None:
    attributes["polyline_is_path"] = not (entity.is_polygon_mesh or entity.is_poly_face_mesh) and (
        entity.is_2d_polyline or entity.is_3d_polyline
    )
    vertices = entity.vertices
    if not vertices:
        return None
    points = [_point(v.dxf.location) for v in vertices]
    fit_flags = POLYLINE_CURVE_FIT_VERTICES_ADDED | POLYLINE_SPLINE_FIT_VERTICES_ADDED
    if entity.is_2d_polyline:
        bulges = [float(v.dxf.get("bulge", 0)) for v in vertices]
        normal = entity.dxf.extrusion
        # Fitted paths may mix generated and control vertices. Their chain is not a length.
        if (
            not (entity.dxf.flags & fit_flags)
            and not any(v.dxf.flags for v in vertices)
            and normal.magnitude > 0
            and all(math.isfinite(c) for c in normal)
        ):
            horizontal = normal.x == normal.y == 0
            attributes["polyline_plane"] = "horizontal" if horizontal else "tilted"
            # Keep tilted paths in their drawing plane. Map horizontal -Z into world XY.
            sign = -1 if horizontal and normal.z < 0 else 1
            elevation = sign * entity.dxf.elevation.z
            points = [Point2D(x=sign * p.x, y=p.y, z=elevation) for p in points]
            bulges = [sign * b for b in bulges]
        if attributes.get("polyline_plane") != "horizontal":
            # Ordinary -Z paths above already have world XY and corrected bulge signs.
            if normal != (0, 0, 1) and normal.magnitude > 0:
                attributes["polyline_normal"] = tuple(normal)
            elevation = entity.dxf.elevation.z
            attributes["polyline_elevation"] = elevation
            vertex = vertices[0].dxf.location
            attributes["world_insert"] = tuple(
                entity.ocs().to_wcs(Vec3(vertex.x, vertex.y, elevation))
            )
        if any(bulges):
            attributes["bulges"] = bulges
    elif (
        entity.is_3d_polyline
        and not entity.is_polygon_mesh
        and not entity.is_poly_face_mesh
        and not (entity.dxf.flags & fit_flags)
        and all(v.dxf.flags in (0, VTX_3D_POLYLINE_VERTEX) for v in vertices)
    ):
        attributes["spatial_polyline"] = True
    _store_vertices(attributes, points)
    attributes["is_closed"] = bool(entity.is_closed)
    return points[0]


def _build_entity_geometry(
    dxf_type: str,
    insert_point: Point2D | None,
    attributes: dict[str, Any],
) -> EntityGeometry | None:
    """Build the normalized geometry model from parsed entity data."""
    raw_vertices = attributes.get("vertices", [])
    elevations = attributes.get("vertex_elevations", [])
    vertices = [
        _point(vertex, z=elevations[index] if index < len(elevations) else None)
        for index, vertex in enumerate(raw_vertices)
    ]

    if dxf_type == "LINE" and insert_point is not None:
        end = attributes.get("end_point")
        if end is not None:
            return EntityGeometry(
                kind=GeometryKind.LINE,
                points=[insert_point, _point(end, z=attributes.get("end_z"))],
            )
    if dxf_type in {"LWPOLYLINE", "POLYLINE", "LEADER"} and vertices:
        return EntityGeometry(
            kind=GeometryKind.POLYLINE,
            points=vertices,
            closed=bool(attributes.get("is_closed", False)),
        )
    if dxf_type == "SPLINE" and vertices:
        return EntityGeometry(kind=GeometryKind.SPLINE, points=vertices)
    if dxf_type in {"HATCH", "SOLID"} and vertices:
        return EntityGeometry(kind=GeometryKind.POLYGON, points=vertices, closed=True)
    if dxf_type == "CIRCLE" and insert_point is not None:
        return EntityGeometry(
            kind=GeometryKind.CIRCLE,
            points=[insert_point],
            radius=float(attributes["radius"]),
            closed=True,
        )
    if dxf_type == "ARC" and insert_point is not None:
        return EntityGeometry(
            kind=GeometryKind.ARC,
            points=[insert_point],
            radius=float(attributes["radius"]),
            start_angle=float(attributes["start_angle"]),
            end_angle=float(attributes["end_angle"]),
        )
    if dxf_type == "ELLIPSE" and insert_point is not None:
        return EntityGeometry(
            kind=GeometryKind.ELLIPSE,
            points=[insert_point],
            major_axis=tuple(attributes["major_axis"]),
            ratio=float(attributes["ratio"]),
            closed=True,
        )
    if insert_point is not None:
        return EntityGeometry(kind=GeometryKind.POINT, points=[insert_point])
    return None


def _normalize_rotation(deg: float) -> float:
    """Normalize rotation to [0, 360)."""
    return deg % 360.0


def _extract_text_geometry(entity: ezdxf.entities.DXFGraphic) -> TextGeometry:
    """Extract text geometry from a DXF TEXT entity."""
    dxf = entity.dxf
    return TextGeometry(
        height=dxf.get("height", None),
        rotation=_normalize_rotation(dxf.get("rotation", 0.0)),
        halign=dxf.get("halign", 0),
        valign=dxf.get("valign", 0),
        width_factor=dxf.get("width", 1.0),
        oblique=dxf.get("oblique", 0.0),
        provenance=TextProvenance.NATIVE_CAD_TEXT,
    )


def _extract_mtext_geometry(entity: ezdxf.entities.DXFGraphic) -> TextGeometry:
    """Extract text geometry from a DXF MTEXT entity."""
    dxf = entity.dxf
    direction = dxf.get("text_direction", None)
    rotation = (
        math.degrees(math.atan2(direction[1], direction[0]))
        if direction is not None
        else dxf.get("rotation", 0.0)
    )
    return TextGeometry(
        height=dxf.get("char_height", None),
        rotation=_normalize_rotation(rotation),
        attachment_point=dxf.get("attachment_point", None),
        char_height=dxf.get("char_height", None),
        provenance=TextProvenance.NATIVE_CAD_TEXT,
    )


def _generate_load_warnings(
    entities: list[EntityRef],
    layers: list[LayerRule],
    unsupported_types: list[str],
) -> list[LoadWarning]:
    """Generate actionable warnings based on loading results."""
    warnings: list[LoadWarning] = []

    # EMPTY_DRAWING: no supported entities at all
    if not entities:
        warnings.append(
            LoadWarning(
                code="EMPTY_DRAWING",
                message="Drawing has 0 supported entities.",
                severity="error",
            )
        )
        return warnings  # No point checking further

    # UNSUPPORTED_TYPES: some entity types were skipped
    if unsupported_types:
        warnings.append(
            LoadWarning(
                code="UNSUPPORTED_TYPES",
                message=(
                    f"{len(unsupported_types)} entity type(s) skipped: "
                    f"{', '.join(unsupported_types)}. These cannot be edited."
                ),
                severity="info",
                details={"types": unsupported_types},
            )
        )

    # ALL_PROTECTED: every entity is on a protected layer
    protected_upper = {p.upper() for p in settings.protected_layers}
    protected_upper.update(layer.name.upper() for layer in layers if layer.locked)
    editable = [e for e in entities if e.layer.upper() not in protected_upper]
    if not editable:
        warnings.append(
            LoadWarning(
                code="ALL_PROTECTED",
                message="All entities are on protected layers. No editable entities.",
                severity="warning",
            )
        )

    # LARGE_DRAWING: many entities may cause large LLM context
    if len(entities) >= 500:
        warnings.append(
            LoadWarning(
                code="LARGE_DRAWING",
                message=f"Drawing has {len(entities)} entities. LLM context may be large.",
                severity="info",
                details={"entity_count": len(entities)},
            )
        )

    return warnings


def _build_layer_rules(doc: ezdxf.document.Drawing) -> list[LayerRule]:
    """Build layer rules from the DXF layer table, marking protected layers."""
    rules = []
    for layer in doc.layers:
        name = layer.dxf.name
        is_off = layer.is_off() if callable(layer.is_off) else layer.is_off
        is_frozen = layer.is_frozen() if callable(layer.is_frozen) else layer.is_frozen
        rules.append(
            LayerRule(
                name=name,
                protected=layer.is_locked()
                or name.upper() in [pl.upper() for pl in settings.protected_layers],
                locked=layer.is_locked(),
                visible=not is_off,
                frozen=bool(is_frozen),
                color=layer.color,
            )
        )
    return rules
