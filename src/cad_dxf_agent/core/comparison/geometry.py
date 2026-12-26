"""Geometry extraction — reads ezdxf entities into GeometrySnapshot objects."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, cast

import ezdxf
from ezdxf.entities import Insert, MText, Polyline, Text
from ezdxf.math import Matrix44

from ...models.cad_schema import EntityType, Point2D, TextGeometry
from ...models.comparison_schema import (
    BBoxRegion,
    ComparisonConfig,
    ComparisonProfile,
    GeometrySnapshot,
)
from ...otel import get_tracer
from ..classic_polyline import ordinary_path, segment_data
from ..dxf_reader import _elevation, _extract_mtext_geometry, _extract_text_geometry, _point
from .annotations import capture_annotation, transform_annotations
from .appearance import appearance_reader
from .block_references import block_instance_properties

logger = logging.getLogger(__name__)
tracer = get_tracer(__name__)

# Entity types we know how to extract geometry from
_EXTRACTABLE_TYPES = {t.value for t in EntityType}


def extract_snapshots(
    dxf_path: str | Path,
    config: ComparisonConfig | None = None,
    _profile_warnings: list[str] | None = None,
    _source: str = "",
    _document: ezdxf.document.Drawing | None = None,
    *,
    unit_scale: float = 1.0,
) -> list[GeometrySnapshot]:
    """Extract GeometrySnapshot objects from all model-space entities in a DXF.

    Args:
        dxf_path: Path to the DXF file.
        config: Optional comparison config for layer/type filtering.
        unit_scale: Convert native coordinates to comparison units before spatial filtering.
        _profile_warnings: If provided, profile warnings are appended to this list.
        _source: Label (e.g. "master") prepended to profile warnings.

    Returns:
        List of GeometrySnapshot with full point data per entity.
    """
    with tracer.start_as_current_span("cad.compare.extract_snapshots") as span:
        config = config or ComparisonConfig()
        dxf_path = Path(dxf_path)

        span.set_attribute("cad.compare.file", dxf_path.name)

        if not dxf_path.exists():
            raise FileNotFoundError(f"DXF file not found: {dxf_path}")

        doc = _document if _document is not None else ezdxf.readfile(str(dxf_path))
        msp = doc.modelspace()

        ignored_upper = {layer.upper() for layer in config.ignored_layers}
        focus_types = (
            {t.value for t in config.focus_entity_types} if config.focus_entity_types else None
        )

        snapshots: list[GeometrySnapshot] = []

        read_appearance = appearance_reader(doc, unit_scale)
        for entity in msp:
            dxf_type = entity.dxftype()

            if dxf_type not in _EXTRACTABLE_TYPES:
                continue

            if focus_types and dxf_type not in focus_types:
                continue

            layer = entity.dxf.layer
            if layer.upper() in ignored_upper:
                continue

            snap = _extract_one(entity, dxf_type)
            if snap is not None:
                snap.attributes["appearance"] = read_appearance(entity)
                snapshots.append(snap)

        # Detect xrefs and dynamic blocks in INSERT entities
        xref_warnings = _detect_xrefs_and_dynblocks(doc, snapshots, _source)
        if _profile_warnings is not None:
            _profile_warnings.extend(xref_warnings)

        snapshots = scale_snapshots(snapshots, unit_scale)
        if config.profile:
            pre_profile_count = len(snapshots)
            snapshots = apply_profile(snapshots, config.profile)

            if _profile_warnings is not None:
                _profile_warnings.extend(
                    check_profile_warnings(
                        pre_profile_count, snapshots, config.profile, source=_source
                    )
                )

        span.set_attribute("cad.compare.entities_extracted", len(snapshots))
        span.set_attribute("cad.compare.ignored_layers", len(config.ignored_layers))

        return snapshots


def scale_snapshots(snapshots: list[GeometrySnapshot], factor: float) -> list[GeometrySnapshot]:
    """Scale geometric lengths while preserving dimensionless entity metadata."""
    if factor == 1.0:
        return snapshots

    matrix = Matrix44.scale(factor)
    scaled: list[GeometrySnapshot] = []
    for snap in snapshots:
        attributes = dict(snap.attributes)
        transform_annotations(attributes, matrix)
        for spacing in (
            "row_spacing",
            "column_spacing",
            "thickness",
            "default_start_width",
            "default_end_width",
        ):
            if spacing in attributes:
                attributes[spacing] *= factor
        if "radius" in attributes:
            attributes["radius"] = float(attributes["radius"]) * factor
        if "const_width" in attributes:
            attributes["const_width"] *= factor
        if "vertex_shape" in attributes:
            attributes["vertex_shape"] = [
                (start * factor, end * factor, bulge)
                for start, end, bulge in attributes["vertex_shape"]
            ]
        if "major_axis" in attributes:
            axis = attributes["major_axis"]
            attributes["major_axis"] = tuple(float(value) * factor for value in axis)

        text_geometry = snap.text_geometry
        if text_geometry is not None:
            text_geometry = text_geometry.model_copy(
                update={
                    "height": (
                        text_geometry.height * factor if text_geometry.height is not None else None
                    ),
                    "char_height": (
                        text_geometry.char_height * factor
                        if text_geometry.char_height is not None
                        else None
                    ),
                }
            )

        scaled.append(
            snap.model_copy(
                update={
                    "points": [
                        Point2D(
                            x=p.x * factor,
                            y=p.y * factor,
                            z=p.z * factor if p.z is not None else None,
                        )
                        for p in snap.points
                    ],
                    "attributes": attributes,
                    "text_geometry": text_geometry,
                    "stable_id": None,
                }
            )
        )
    return scaled


def apply_profile(
    snapshots: list[GeometrySnapshot],
    profile: ComparisonProfile,
) -> list[GeometrySnapshot]:
    """Filter snapshots through a ComparisonProfile.

    Filter order (each step reduces the list):
    1. Entity type — keep only matching types if include_entity_types is set
    2. Layer include — keep only layers matching at least one regex
    3. Layer exclude — drop layers matching any regex
    4. Region exclude — drop entities whose centroid falls inside any exclude_regions
    """
    result = snapshots

    # 1. Entity type filter
    if profile.include_entity_types:
        allowed = {t for t in profile.include_entity_types}
        result = [s for s in result if s.entity_type in allowed]

    # 2. Layer include (keep only matching)
    if profile.include_layers:
        compiled = [re.compile(p, re.IGNORECASE) for p in profile.include_layers]
        result = [s for s in result if any(r.search(s.layer) for r in compiled)]

    # 3. Layer exclude (drop matching)
    if profile.exclude_layers:
        compiled = [re.compile(p, re.IGNORECASE) for p in profile.exclude_layers]
        result = [s for s in result if not any(r.search(s.layer) for r in compiled)]

    # 4. Region exclude (drop centroids inside any bbox)
    if profile.exclude_regions:
        regions = profile.exclude_regions
        result = [
            s for s in result if not any(r.contains(s.centroid.x, s.centroid.y) for r in regions)
        ]

    return result


# Title-block layer patterns (case-insensitive).
# Note: ^border is intentionally excluded — border layers often cover the entire
# sheet perimeter and would produce an exclude region spanning the full drawing.
_TITLEBLOCK_PATTERNS = [
    re.compile(r"^title", re.IGNORECASE),
    re.compile(r"^seal", re.IGNORECASE),
    re.compile(r"^revision", re.IGNORECASE),
]


def detect_titleblock_region(
    snapshots: list[GeometrySnapshot],
    padding: float = 5.0,
) -> BBoxRegion | None:
    """Auto-detect the title block region from entities on title-related layers.

    Returns a BBoxRegion covering all points on matching layers (with padding),
    or None if no title-block entities are found.
    """
    all_pts: list[tuple[float, float]] = []
    for snap in snapshots:
        if any(p.search(snap.layer) for p in _TITLEBLOCK_PATTERNS):
            for pt in snap.points:
                all_pts.append((pt.x, pt.y))

    if not all_pts:
        return None

    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    return BBoxRegion(
        min_x=min(xs) - padding,
        min_y=min(ys) - padding,
        max_x=max(xs) + padding,
        max_y=max(ys) + padding,
    )


def check_profile_warnings(
    before_count: int,
    after_snapshots: list[GeometrySnapshot],
    profile: ComparisonProfile,
    source: str = "",
) -> list[str]:
    """Check for suspicious profile filtering results.

    Args:
        before_count: Number of snapshots before profile filtering.
        after_snapshots: Snapshots remaining after filtering.
        profile: The profile that was applied.
        source: Optional label (e.g. "master", "revision") prepended to warnings.

    Returns a list of warning strings (empty if everything looks fine).
    """
    if before_count == 0:
        return []

    after_count = len(after_snapshots)
    excluded_count = before_count - after_count
    excluded_pct = excluded_count / before_count
    prefix = f"{source}: " if source else ""

    warnings: list[str] = []

    if after_count == 0:
        warnings.append(
            f"{prefix}Profile '{profile.name}' excluded all {before_count} entities — "
            "no geometry remains for comparison."
        )
        return warnings

    if excluded_pct > 0.80:
        warnings.append(
            f"{prefix}Profile '{profile.name}' excluded {excluded_pct:.0%} of entities "
            f"({excluded_count}/{before_count})."
        )

    if profile.include_entity_types:
        structural_types = {EntityType.LINE, EntityType.LWPOLYLINE}
        remaining_types = {s.entity_type for s in after_snapshots}
        if not remaining_types & structural_types:
            warnings.append(
                f"{prefix}Profile '{profile.name}' filtered out all "
                "LINE/LWPOLYLINE entities — structural geometry may be missing."
            )

    return warnings


def _detect_xrefs_and_dynblocks(
    doc: ezdxf.document.Drawing,
    snapshots: list[GeometrySnapshot],
    source: str = "",
) -> list[str]:
    """Detect xref references and dynamic blocks among INSERT entities.

    Returns warning strings for each detected issue.
    Does not fail — entities are still included in comparison.
    """
    warnings: list[str] = []
    prefix = f"{source}: " if source else ""

    xref_blocks: set[str] = set()
    dynblock_names: set[str] = set()

    for block_layout in doc.blocks:
        block_record = block_layout.block
        if block_record is None:
            continue

        flags = block_record.dxf.get("flags", 0)
        if flags & (4 | 8):  # BLK_XREF or BLK_XREF_OVERLAY
            xref_blocks.add(block_layout.name)

        # Check for dynamic block (ACAD_ENHANCEDBLOCK in extension dict)
        try:
            xdict = block_record.extension_dict
            if xdict is not None and "ACAD_ENHANCEDBLOCK" in xdict:
                dynblock_names.add(block_layout.name)
        except Exception:
            logger.debug("Block %s: extension dict read failed", block_layout.name)

    # Count INSERT snapshots referencing xref/dynblock
    xref_count = sum(1 for s in snapshots if s.block_name in xref_blocks)
    dynblock_count = sum(1 for s in snapshots if s.block_name in dynblock_names)

    if xref_count > 0:
        names = ", ".join(sorted(xref_blocks))
        warnings.append(
            f"{prefix}File contains {xref_count} external reference(s) ({names}). "
            "Xref content is not resolved — comparison covers host-file entities only."
        )

    if dynblock_count > 0:
        names = ", ".join(sorted(dynblock_names))
        warnings.append(
            f"{prefix}File contains {dynblock_count} dynamic block(s) ({names}). "
            "Dynamic properties may affect comparison accuracy."
        )

    return warnings


def _extract_one(
    entity: ezdxf.entities.DXFGraphic,
    dxf_type: str,
) -> GeometrySnapshot | None:
    """Extract full geometry from a single ezdxf entity."""
    handle = entity.dxf.handle
    layer = entity.dxf.layer
    points: list[Point2D] = []
    text_content: str | None = None
    block_name: str | None = None
    attributes: dict[str, Any] = {}
    text_geometry: TextGeometry | None = None

    try:
        if dxf_type == "LINE":
            start = entity.dxf.start
            end = entity.dxf.end
            points = [_point(start), _point(end)]

        elif dxf_type == "LWPOLYLINE":
            raw = list(entity.get_points(format="xyseb"))  # type: ignore[attr-defined]
            elevation = _elevation(entity.dxf.get("elevation", None))
            points = [_point(p[:2], z=elevation) for p in raw]
            normal = entity.dxf.extrusion.normalize()
            if tuple(normal) != (0, 0, 1):
                # Register world coordinates and retain the native plane for replay.
                points = [_point(p) for p in entity.vertices_in_wcs()]  # type: ignore[attr-defined]
                attributes["extrusion"] = tuple(normal)
            attributes["closed"] = bool(entity.closed)  # type: ignore[attr-defined]
            attributes["const_width"] = entity.dxf.get("const_width", 0.0)
            if any(any(p[2:]) for p in raw):
                attributes["vertex_shape"] = [tuple(p[2:]) for p in raw]

        elif isinstance(entity, Text) and dxf_type == "TEXT":
            attributes["annotation"] = capture_annotation(entity)
            insert = entity.ocs().to_wcs(entity.dxf.insert)
            points = [_point(insert)]
            text_content = entity.dxf.text
            text_geometry = _extract_text_geometry(entity)
            text_geometry.height = entity.dxf.height

        elif isinstance(entity, MText) and dxf_type == "MTEXT":
            attributes["annotation"] = capture_annotation(entity)
            insert = entity.dxf.insert
            points = [_point(insert)]
            text_content = cast(str, entity.all_columns_plain_text())
            text_geometry = _extract_mtext_geometry(entity)
            text_geometry.height = text_geometry.char_height = entity.dxf.char_height

        elif dxf_type == "INSERT":
            insert = entity.dxf.insert
            points = [_point(insert)]
            block_name = entity.dxf.name
            attributes["insert_xscale"] = entity.dxf.get("xscale", 1.0)
            attributes["insert_yscale"] = entity.dxf.get("yscale", 1.0)
            attributes["insert_rotation"] = entity.dxf.get("rotation", 0.0) % 360.0
            if isinstance(entity, Insert):
                points = [_point(entity.ocs().to_wcs(insert))]
                attributes.update(block_instance_properties(entity))

        elif dxf_type in ("CIRCLE", "ARC"):
            points = [_point(entity.ocs().to_wcs(entity.dxf.center))]
            attributes["radius"] = entity.dxf.radius
            attributes["extrusion"] = tuple(entity.dxf.extrusion.normalize())
            attributes["thickness"] = entity.dxf.get("thickness", 0.0)
            if dxf_type == "ARC":
                attributes["start_angle"] = entity.dxf.start_angle
                attributes["end_angle"] = entity.dxf.end_angle

        elif isinstance(entity, Polyline) and ordinary_path(entity):
            normal = entity.dxf.extrusion.normalize()
            points = [_point(p) for p in entity.points_in_wcs()]
            attributes.update(
                classic_2d=True,
                closed=bool(entity.is_closed),
                default_start_width=entity.dxf.default_start_width,
                default_end_width=entity.dxf.default_end_width,
                extrusion=tuple(normal),
                vertex_shape=segment_data(entity),
            )

        elif dxf_type == "POLYLINE":
            try:
                vertices = list(entity.vertices)  # type: ignore[attr-defined]
                points = [_point(v.dxf.location) for v in vertices]
            except Exception:
                logger.debug("POLYLINE %s: vertex read failed", handle)
                return None

        elif dxf_type == "DIMENSION":
            text_content = entity.dxf.get("text", "") or ""
            try:
                insert = entity.dxf.insert
                points = [_point(insert)]
            except Exception:
                try:
                    defpoint = entity.dxf.defpoint
                    points = [_point(defpoint)]
                except Exception:
                    logger.debug("DIMENSION %s: no insert or defpoint", handle)
                    return None

        elif dxf_type == "ELLIPSE":
            center = entity.dxf.center
            points = [_point(center)]
            attributes["ratio"] = entity.dxf.ratio
            major = entity.dxf.major_axis
            attributes["major_axis"] = (major.x, major.y, major.z)
            normal = entity.dxf.extrusion
            attributes["extrusion"] = tuple(normal if normal.is_null else normal.normalize())
            attributes["start_param"] = entity.dxf.start_param
            attributes["end_param"] = entity.dxf.end_param

        elif dxf_type == "SPLINE":
            try:
                ctrl = list(entity.control_points)  # type: ignore[attr-defined]
                points = [_point(p) for p in ctrl]
            except Exception:
                logger.debug("SPLINE %s: control point read failed", handle)
                return None

        elif dxf_type == "HATCH":
            elevation = _elevation(entity.dxf.get("elevation", None))
            try:
                paths = entity.paths  # type: ignore[attr-defined]
                if paths:
                    for path in paths:
                        for v in getattr(path, "vertices", []):
                            points.append(_point(v, z=elevation))
            except Exception:
                logger.debug("HATCH %s: boundary read failed", handle)
            if not points:
                return None

        elif dxf_type == "MLEADER":
            try:
                ctx = entity.context  # type: ignore[attr-defined]
                if hasattr(ctx, "mtext") and ctx.mtext:
                    text_content = ctx.mtext.default_content
                    points = [_point(ctx.mtext.insert)]
            except Exception:
                logger.debug("MLEADER %s: context read failed", handle)
                return None

        elif dxf_type == "LEADER":
            try:
                vertices = list(entity.vertices)  # type: ignore[attr-defined]
                points = [_point(v) for v in vertices]
            except Exception:
                logger.debug("LEADER %s: vertex read failed", handle)
                return None

        elif dxf_type == "SOLID":
            try:
                for attr in ("vtx0", "vtx1", "vtx2", "vtx3"):
                    vtx = getattr(entity.dxf, attr, None)
                    if vtx is not None:
                        points.append(_point(vtx))
            except Exception:
                logger.debug("SOLID %s: vertex read failed", handle)
                return None

        else:
            return None

    except Exception:
        logger.debug("Failed to extract geometry from %s %s", dxf_type, handle)
        return None

    if not points:
        return None

    return GeometrySnapshot(
        handle=handle,
        entity_type=EntityType(dxf_type),
        layer=layer,
        points=points,
        text_content=text_content,
        block_name=block_name,
        attributes=attributes,
        text_geometry=text_geometry,
    )
