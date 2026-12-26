"""Diff overlay — write color-coded change layers to a DXF file."""

from __future__ import annotations

import math
from pathlib import Path

import ezdxf
from ezdxf import xref
from ezdxf.document import Drawing
from ezdxf.entities import DXFGraphic, Ellipse, Hatch, Insert, Polyline, Solid
from ezdxf.entities.boundary_paths import PolylinePath
from ezdxf.math import Matrix44, Vec3, arc_angle_span_deg

from ...models.cad_schema import Point2D
from ...models.comparison_schema import (
    ChangeCategory,
    ComparisonResult,
    DiffOverlayLayers,
    EntityChange,
    GeometrySnapshot,
)
from ...otel import get_tracer
from ..comparison_sources import source_hash, source_hashes
from ..save_as import staged_save
from ..units import conversion_factor, drawing_unit_from_document
from .annotation_width import annotation_width
from .annotations import mtext_columns
from .circular import circular_properties
from .polyline import classic_geometry, native_polyline

tracer = get_tracer(__name__)


def write_diff_overlay(
    master_path: str | Path,
    comparison_result: ComparisonResult,
    output_path: str | Path,
    *,
    revision_path: str | Path | None = None,
) -> Path:
    """Write a diff overlay DXF based on comparison results.

    Opens the master DXF, adds overlay layers, duplicates changed entities
    onto the appropriate color-coded layer, and saves to output_path.

    Args:
        master_path: Path to the master DXF (used as the base).
        comparison_result: Classified changes from the comparison engine.
        output_path: Where to save the overlay DXF.
        revision_path: Original revision DXF for native geometry and resource import.

    Returns:
        Path to the saved overlay DXF.
    """
    with tracer.start_as_current_span("cad.compare.write_diff_overlay") as span:
        master_path = Path(master_path)
        output_path = Path(output_path)

        span.set_attribute("cad.compare.output_file", output_path.name)

        revision = Path(revision_path) if revision_path is not None else None
        if revision is not None and comparison_result.source_sha256 is not None:
            source_hashes(master_path, revision, comparison_result.source_sha256)

        doc = ezdxf.readfile(str(master_path))
        msp = doc.modelspace()

        # Create overlay layers
        for layer_name, color_code in DiffOverlayLayers.ALL:
            if layer_name not in doc.layers:
                doc.layers.add(layer_name, color=color_code)

        if revision is not None:
            revised_doc = ezdxf.readfile(revision)
            _draw_native_changes(doc, revised_doc, comparison_result)
        else:
            for change in comparison_result.changes:
                if change.category != ChangeCategory.UNCHANGED:
                    _draw_change(msp, change)
        span.set_attribute("cad.compare.changes_drawn", comparison_result.total_changes)
        with staged_save(output_path, ".dxf", master_path, revision, overwrite=True) as staged:
            doc.saveas(str(staged))
            if comparison_result.source_sha256 is not None:
                master_hash, revision_hash = comparison_result.source_sha256
                source_hash(master_path, master_hash)
                if revision is not None:
                    source_hash(revision, revision_hash)
        return output_path


def _draw_change(
    msp: ezdxf.layouts.BaseLayout,
    change: EntityChange,
) -> None:
    """Draw one change onto the appropriate overlay layer."""
    category = change.category

    if category == ChangeCategory.ADDED:
        layer_name = DiffOverlayLayers.ADDED[0]
        snap = change.revision_snapshot
        if snap:
            _draw_snapshot(msp, snap, layer_name)

    elif category == ChangeCategory.REMOVED:
        layer_name = DiffOverlayLayers.REMOVED[0]
        snap = change.master_snapshot
        if snap:
            _draw_snapshot(msp, snap, layer_name)

    elif category == ChangeCategory.MODIFIED:
        layer_name = DiffOverlayLayers.MODIFIED[0]
        # Draw both master (will appear as old) and revision (as new)
        if change.master_snapshot:
            _draw_snapshot(msp, change.master_snapshot, layer_name)
        if change.revision_snapshot:
            _draw_snapshot(msp, change.revision_snapshot, layer_name)

    elif category == ChangeCategory.MOVED:
        layer_name = DiffOverlayLayers.MOVED[0]
        # Draw entity at new position
        if change.revision_snapshot:
            _draw_snapshot(msp, change.revision_snapshot, layer_name)
        # Draw displacement arrow from old centroid to new centroid
        if change.master_snapshot and change.revision_snapshot:
            _draw_arrow(
                msp,
                change.master_snapshot.centroid,
                change.revision_snapshot.centroid,
                layer_name,
            )


def _xyz(point: Point2D) -> tuple[float, float, float]:
    return point.x, point.y, point.z or 0.0


def _draw_snapshot(
    msp: ezdxf.layouts.BaseLayout,
    snap: GeometrySnapshot,
    layer: str,
) -> None:
    """Recreate entity geometry on the specified overlay layer."""
    etype = snap.entity_type.value

    if etype == "LINE" and len(snap.points) >= 2:
        msp.add_line(
            _xyz(snap.points[0]),
            _xyz(snap.points[1]),
            dxfattribs={"layer": layer},
        )

    elif etype == "LWPOLYLINE" and len(snap.points) >= 2:
        pts, attrs, closed = native_polyline(
            [p.model_dump(exclude_none=True) for p in snap.points], snap.attributes
        )
        msp.add_lwpolyline(pts, format="xyseb", close=closed, dxfattribs={"layer": layer, **attrs})

    elif etype in ("TEXT", "MTEXT") and snap.points:
        text = snap.text_content or ""
        height = snap.text_geometry.height if snap.text_geometry else None
        record = snap.attributes.get("annotation")
        width = annotation_width(etype, record) if record else {}
        if etype == "TEXT":
            msp.add_text(
                text,
                dxfattribs={
                    "layer": layer,
                    "height": height if height is not None else 1.0,
                    "width": width.get("width_factor", 1.0),
                    "insert": _xyz(snap.points[0]),
                },
            )
        else:
            msp.add_mtext(
                "".join(mtext_columns(record)) if record else text,
                dxfattribs={
                    "layer": layer,
                    "insert": _xyz(snap.points[0]),
                    "char_height": height if height is not None else 1.0,
                    "width": width.get("wrap_width", 0.0),
                },
            )

    elif etype == "INSERT" and snap.points:
        # Can't copy block refs without the block def — draw a marker instead
        p = snap.points[0]
        _draw_marker(msp, p, layer, label=snap.block_name or "BLK")

    elif etype in ("CIRCLE", "ARC") and snap.points:
        attrs = {"radius": 1.0, "start_angle": 0.0, "end_angle": 360.0, **snap.attributes}
        native = circular_properties(etype, _xyz(snap.points[0]), attrs)
        msp.new_entity(etype, {"layer": layer, **native})

    elif etype == "POLYLINE" and snap.attributes.get("classic_2d"):
        pts, attrs, closed = classic_geometry(
            [p.model_dump(exclude_none=True) for p in snap.points], snap.attributes
        )
        msp.add_polyline2d(pts, format="xyseb", close=closed, dxfattribs={"layer": layer, **attrs})

    elif etype == "POLYLINE" and len(snap.points) >= 2:
        msp.add_polyline3d([_xyz(p) for p in snap.points], dxfattribs={"layer": layer})

    elif etype == "ELLIPSE" and snap.points:
        ratio = snap.attributes.get("ratio", 0.5)
        major_axis = snap.attributes.get("major_axis", (5, 0, 0))
        msp.add_ellipse(
            center=_xyz(snap.points[0]),
            major_axis=major_axis,
            ratio=ratio,
            start_param=snap.attributes.get("start_param", 0.0),
            end_param=snap.attributes.get("end_param", math.tau),
            dxfattribs={"layer": layer, "extrusion": snap.attributes.get("extrusion", (0, 0, 1))},
        )

    elif snap.points:
        # Fallback: draw a marker at centroid
        _draw_marker(msp, snap.centroid, layer, label=etype)


def _draw_arrow(
    msp: ezdxf.layouts.BaseLayout,
    from_pt: Point2D,
    to_pt: Point2D,
    layer: str,
) -> None:
    """Draw a simple line from old position to new position."""
    msp.add_line(
        _xyz(from_pt),
        _xyz(to_pt),
        dxfattribs={"layer": layer},
    )


def _draw_marker(
    msp: ezdxf.layouts.BaseLayout,
    point: Point2D,
    layer: str,
    label: str = "X",
    size: float = 1.0,
) -> None:
    """Draw an X marker with label at the given point."""
    x, y, z = _xyz(point)
    msp.add_line((x - size, y - size, z), (x + size, y + size, z), dxfattribs={"layer": layer})
    msp.add_line((x - size, y + size, z), (x + size, y - size, z), dxfattribs={"layer": layer})
    msp.add_text(
        label,
        dxfattribs={"layer": layer, "height": size * 0.8, "insert": (x + size * 1.2, y, z)},
    )


_LAYERS = {
    ChangeCategory.ADDED: DiffOverlayLayers.ADDED[0],
    ChangeCategory.REMOVED: DiffOverlayLayers.REMOVED[0],
    ChangeCategory.MODIFIED: DiffOverlayLayers.MODIFIED[0],
    ChangeCategory.MOVED: DiffOverlayLayers.MOVED[0],
}


def _source(doc: Drawing, snap: GeometrySnapshot) -> DXFGraphic:
    entity = doc.entitydb.get(snap.handle)
    if (
        not isinstance(entity, DXFGraphic)
        or entity.dxf.owner != doc.modelspace().block_record_handle
        or entity.dxftype() != snap.entity_type.value
        or entity.dxf.layer != snap.layer
    ):
        raise ValueError(
            f"Source model-space entity {snap.handle} no longer matches the comparison"
        )
    return entity


def _highlight(entity: DXFGraphic, layer: str) -> None:
    entity.dxf.layer = layer
    entity.dxf.color = 256  # BYLAYER
    entity.dxf.discard("true_color")
    entity.dxf.discard("color_name")


def _center(entity: DXFGraphic, snap: GeometrySnapshot) -> Vec3:
    # Some snapshot points were read in object coordinates. Read their world
    # positions from the native entity after any registration transform.
    kind = entity.dxftype()
    if kind in ("ARC", "CIRCLE"):
        return entity.ocs().to_wcs(entity.dxf.center)
    if kind in ("INSERT", "TEXT"):
        return entity.ocs().to_wcs(entity.dxf.insert)
    if isinstance(entity, Polyline):
        return Vec3.sum(entity.points_in_wcs()) / len(entity.vertices)
    if isinstance(entity, Solid):
        vertices = entity.wcs_vertices()
        return Vec3.sum(vertices) / len(vertices)
    if isinstance(entity, Hatch):
        # The comparison extracts vertices from polyline boundary paths.
        elevation = entity.dxf.elevation.z
        vertices = [
            Vec3(x, y, elevation)
            for path in entity.paths
            if isinstance(path, PolylinePath)
            for x, y, _ in path.vertices
        ]
        if vertices:
            return entity.ocs().to_wcs(Vec3.sum(vertices) / len(vertices))
    point = snap.centroid
    return Vec3(point.x, point.y, point.z or 0.0)


def _draw_native_changes(master: Drawing, revision: Drawing, result: ComparisonResult) -> None:
    scale = conversion_factor(
        drawing_unit_from_document(revision), drawing_unit_from_document(master)
    )
    transform = scale != 1.0
    matrix = Matrix44.scale(scale)
    alignment = result.alignment_result
    if (
        alignment
        and alignment.confidence > 0
        and (alignment.rotation_deg or any(alignment.translation))
    ):
        transform = True
        matrix = matrix @ Matrix44.z_rotate(math.radians(alignment.rotation_deg))
        matrix = matrix @ Matrix44.translate(*alignment.translation, 0)
    # Use a format capable of representing the revision's original entities.
    if master.dxfversion < revision.dxfversion:
        master.dxfversion = revision.dxfversion

    layout = master.modelspace()
    revision_entities = []
    revision_marks: list[tuple[str, GeometrySnapshot, Vec3 | None]] = []
    for change in result.changes:
        if change.category == ChangeCategory.UNCHANGED:
            continue
        layer = _LAYERS[change.category]
        old_center = None
        if change.master_snapshot is not None:
            old = _source(master, change.master_snapshot)
            if change.category == ChangeCategory.MOVED:
                old_center = _center(old, change.master_snapshot)
            else:
                clone = old.copy()
                _highlight(clone, layer)
                layout.add_entity(clone)
        if change.revision_snapshot is not None:
            revision_entities.append(_source(revision, change.revision_snapshot))
            revision_marks.append((layer, change.revision_snapshot, old_center))

    if not revision_entities:
        return
    # LoadEntities inserts the copies in request order, importing their block,
    # text-style and other dependencies once for the entire revision.
    start = len(layout)
    loader = xref.Loader(revision, master, conflict_policy=xref.ConflictPolicy.XREF_PREFIX)
    loader.add_command(xref.LoadEntities(revision_entities, layout))
    loader.execute(xref_prefix="REVISION")
    copies = list(layout)[start:]
    if len(copies) != len(revision_marks):
        raise ValueError("Could not import every changed revision entity")
    for clone, (layer, snap, old_center) in zip(copies, revision_marks, strict=True):
        if clone.dxftype() != snap.entity_type.value:
            raise ValueError(
                f"Unexpected entity type while importing revision handle {snap.handle}"
            )
        if transform and isinstance(clone, Ellipse):
            # Our registration is a rotation, translation and uniform unit conversion.
            # Retain the native parameter basis, signed ratio and zero-length intervals.
            clone.dxf.center = matrix.transform(clone.dxf.center)
            clone.dxf.major_axis = matrix.transform_direction(clone.dxf.major_axis)
            clone.dxf.extrusion = matrix.transform_direction(clone.dxf.extrusion).normalize()
            clone.post_transform(matrix)
        elif transform:
            clone.transform(matrix)
            if (
                clone.dxftype() == "ARC"
                and arc_angle_span_deg(clone.dxf.start_angle, clone.dxf.end_angle) == 360
                and "start_angle" in snap.attributes
            ):
                # ezdxf preserves the full circle but leaves its start bearing unregistered.
                clone.dxf.start_angle = snap.attributes["start_angle"]
                clone.dxf.end_angle = clone.dxf.start_angle + 360
            if isinstance(clone, Insert) and scale != 1:
                # DXF grid spacing is independent of the block instance scale.
                for field in ("row_spacing", "column_spacing"):
                    if clone.dxf.hasattr(field):
                        setattr(clone.dxf, field, getattr(clone.dxf, field) * scale)
        _highlight(clone, layer)
        if old_center is not None:
            layout.add_line(old_center, _center(clone, snap), dxfattribs={"layer": layer})
