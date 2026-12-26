"""Change classification — categorize matched entities as added/removed/modified/moved."""

from __future__ import annotations

import math

from ezdxf.math import Vec3, arc_angle_span_deg, arc_angle_span_rad

from ...models.cad_schema import EntityType, Point2D
from ...models.comparison_schema import (
    ChangeCategory,
    ComparisonConfig,
    ComparisonResult,
    EntityChange,
    GeometrySnapshot,
    MatchResult,
)
from ...otel import get_tracer
from .annotation_width import annotation_width, widths_match
from .annotations import describe_mtext_format, mtext_format_key
from .block_references import array_change
from .polyline import active_segments

tracer = get_tracer(__name__)


def classify_changes(
    match_result: MatchResult,
    config: ComparisonConfig | None = None,
) -> ComparisonResult:
    """Classify every entity pair/orphan into a change category.

    Args:
        match_result: Output from the matcher step.
        config: Comparison configuration.

    Returns:
        ComparisonResult with all changes classified and summary counts.
    """
    with tracer.start_as_current_span("cad.compare.classify_changes") as span:
        config = config or ComparisonConfig()
        changes: list[EntityChange] = []

        # Classify matched pairs
        for scored in match_result.pairs:
            change = _classify_pair(scored.master, scored.revision, config)
            change = change.model_copy(
                update={
                    "confidence": scored.confidence,
                    "match_method": scored.method,
                }
            )
            changes.append(change)

        # Unmatched master → REMOVED
        for m_snap in match_result.master_only:
            changes.append(
                EntityChange(
                    category=ChangeCategory.REMOVED,
                    master_snapshot=m_snap,
                    revision_snapshot=None,
                )
            )

        # Unmatched revision → ADDED
        for r_snap in match_result.revision_only:
            changes.append(
                EntityChange(
                    category=ChangeCategory.ADDED,
                    master_snapshot=None,
                    revision_snapshot=r_snap,
                )
            )

        # Build summary
        summary = {cat.value: 0 for cat in ChangeCategory}
        for change in changes:
            summary[change.category.value] += 1

        span.set_attribute("cad.compare.added", summary.get(ChangeCategory.ADDED.value, 0))
        span.set_attribute("cad.compare.removed", summary.get(ChangeCategory.REMOVED.value, 0))
        span.set_attribute("cad.compare.modified", summary.get(ChangeCategory.MODIFIED.value, 0))
        span.set_attribute("cad.compare.moved", summary.get(ChangeCategory.MOVED.value, 0))
        span.set_attribute("cad.compare.unchanged", summary.get(ChangeCategory.UNCHANGED.value, 0))

        return ComparisonResult(changes=changes, summary=summary, config=config)


def _classify_pair(
    m_snap: GeometrySnapshot,
    r_snap: GeometrySnapshot,
    config: ComparisonConfig,
) -> EntityChange:
    """Classify a single matched (master, revision) pair."""
    displacement = Point2D(
        x=r_snap.centroid.x - m_snap.centroid.x,
        y=r_snap.centroid.y - m_snap.centroid.y,
        z=(
            r_snap.centroid.z - m_snap.centroid.z
            if r_snap.centroid.z is not None and m_snap.centroid.z is not None
            else None
        ),
    )
    dist = math.sqrt(
        displacement.x**2
        + displacement.y**2
        + (displacement.z**2 if displacement.z is not None else 0.0)
    )

    points_match = _points_match(m_snap.points, r_snap.points, config.tolerance)
    content_match = _content_matches(m_snap, r_snap)

    if dist < config.move_threshold and points_match and content_match:
        # Everything matches — UNCHANGED
        return EntityChange(
            category=ChangeCategory.UNCHANGED,
            master_snapshot=m_snap,
            revision_snapshot=r_snap,
        )

    if (
        dist >= config.move_threshold
        and _shape_matches_after_translation(
            m_snap.points, r_snap.points, displacement, config.tolerance
        )
        and content_match
    ):
        # Same shape, shifted position — MOVED
        return EntityChange(
            category=ChangeCategory.MOVED,
            master_snapshot=m_snap,
            revision_snapshot=r_snap,
            displacement=displacement,
        )

    # Something changed — MODIFIED
    modifications = _describe_modifications(m_snap, r_snap)
    # An INSERT has one insertion point. Moving it translates the linked ATTRIBs
    # as well, and can be approved independently of a grid or rotation change.
    is_insert = m_snap.entity_type == r_snap.entity_type == EntityType.INSERT
    moved_with_appearance = (
        "appearance" in modifications
        and modifications.keys() <= {"appearance", "changed_point_indices"}
        and _shape_matches_after_translation(
            m_snap.points, r_snap.points, displacement, config.tolerance
        )
    )
    annotation = m_snap.entity_type == r_snap.entity_type and m_snap.entity_type in (
        EntityType.TEXT,
        EntityType.MTEXT,
    )
    translate = (is_insert or annotation or moved_with_appearance) and not points_match
    if translate or is_insert or annotation:
        modifications.pop("changed_point_indices", None)
    return EntityChange(
        category=ChangeCategory.MODIFIED,
        master_snapshot=m_snap,
        revision_snapshot=r_snap,
        modifications=modifications,
        displacement=displacement if translate else None,
    )


def _points_match(a: list[Point2D], b: list[Point2D], tolerance: float) -> bool:
    """Check if two point lists match within tolerance (same count, pairwise)."""
    if len(a) != len(b):
        return False
    tol_sq = tolerance * tolerance
    for pa, pb in zip(a, b, strict=True):
        dist_sq = (pa.x - pb.x) ** 2 + (pa.y - pb.y) ** 2
        if pa.z is not None and pb.z is not None:
            dist_sq += (pa.z - pb.z) ** 2
        if dist_sq > tol_sq:
            return False
    return True


def _shape_matches_after_translation(
    master_pts: list[Point2D],
    revision_pts: list[Point2D],
    displacement: Point2D,
    tolerance: float,
) -> bool:
    """Check if revision points match master points translated by displacement."""
    if len(master_pts) != len(revision_pts):
        return False
    tol_sq = tolerance * tolerance
    for mp, rp in zip(master_pts, revision_pts, strict=True):
        translated_x = mp.x + displacement.x
        translated_y = mp.y + displacement.y
        dist_sq = (translated_x - rp.x) ** 2 + (translated_y - rp.y) ** 2
        if mp.z is not None and rp.z is not None and displacement.z is not None:
            dist_sq += (mp.z + displacement.z - rp.z) ** 2
        if dist_sq > tol_sq:
            return False
    return True


def _content_matches(a: GeometrySnapshot, b: GeometrySnapshot) -> bool:
    """Check if text content, block name, and key attributes match."""
    if a.text_content != b.text_content:
        return False
    if a.matching_block_name != b.matching_block_name:
        return False
    if _geometry_changes(a, b):
        return False
    # Check block ATTRIB text (door tags, room numbers, etc.)
    return a.attributes.get("attribs") == b.attributes.get("attribs")


def _ellipse_changes(a: GeometrySnapshot, b: GeometrySnapshot) -> dict[str, object]:
    """Compare ellipse axes and the swept interval in the same parameter basis."""
    old, new = a.attributes, b.attributes
    old_axis, new_axis = old.get("major_axis"), new.get("major_axis")
    if old_axis is None or new_axis is None:
        return {}
    start, end = old.get("start_param", 0.0), old.get("end_param", math.tau)
    new_start, new_end = new.get("start_param", 0.0), new.get("end_param", math.tau)
    span, new_span = arc_angle_span_rad(start, end), arc_angle_span_rad(new_start, new_end)
    left, right = Vec3(old_axis), Vec3(new_axis)
    old_normal = Vec3(old.get("extrusion", (0, 0, 1)))
    new_normal = Vec3(new.get("extrusion", (0, 0, 1)))
    same_plane = old_normal.isclose(new_normal, abs_tol=1e-9)
    same_axis = left.isclose(right, abs_tol=1e-6)
    phase: float | None = None
    if same_axis:
        phase = 0.0
    elif left.isclose(-right, abs_tol=1e-6):
        phase = math.pi
    elif (
        old.get("ratio") == new.get("ratio")
        and abs(old.get("ratio", 0)) == 1.0
        and math.isclose(left.magnitude, right.magnitude, abs_tol=1e-6)
    ):
        # A circle can use any in-plane axis as its parameter origin.
        phase = math.atan2(old_normal.dot(right.cross(left)), right.dot(left))
    if same_plane and phase is not None and math.isclose(span, new_span, abs_tol=1e-9):
        full = math.isclose(span, math.tau, abs_tol=1e-9)
        if full or abs(math.remainder(start + phase - new_start, math.tau)) <= 1e-9:
            return {}
    fields = {"start_param": (start, new_start), "end_param": (end, new_end)}
    if not same_plane:
        fields["extrusion"] = (tuple(old_normal), tuple(new_normal))
    if not same_axis:
        fields["major_axis"] = (old_axis, new_axis)
    return {
        key: {"from": left, "to": right} for key, (left, right) in fields.items() if left != right
    }


def _geometry_changes(a: GeometrySnapshot, b: GeometrySnapshot) -> dict[str, object]:
    changes: dict[str, object] = {}
    before = a.attributes.get("appearance")
    after = b.attributes.get("appearance")
    if before is not None and after is not None and before != after:
        changes["appearance"] = {"from": before, "to": after}
    if a.entity_type == b.entity_type == EntityType.INSERT:
        grid = array_change(a.attributes, b.attributes)
        if grid:
            changes["block_array"] = grid
    if a.entity_type == b.entity_type and a.entity_type in (EntityType.ARC, EntityType.CIRCLE):
        old_plane = Vec3(a.attributes.get("extrusion", (0, 0, 1)))
        new_plane = Vec3(b.attributes.get("extrusion", (0, 0, 1)))
        if not old_plane.isclose(new_plane, abs_tol=1e-9):
            plane_key = "arc_plane" if a.entity_type == EntityType.ARC else "circle_plane"
            changes[plane_key] = {"from": tuple(old_plane), "to": tuple(new_plane)}
        old_thickness = a.attributes.get("thickness", 0.0)
        new_thickness = b.attributes.get("thickness", 0.0)
        if not math.isclose(old_thickness, new_thickness, abs_tol=1e-9):
            changes["thickness"] = {"from": old_thickness, "to": new_thickness}
    if a.entity_type == b.entity_type == EntityType.POLYLINE and bool(
        a.attributes.get("classic_2d")
    ) != bool(b.attributes.get("classic_2d")):
        changes["polyline_mode"] = {
            "from": bool(a.attributes.get("classic_2d")),
            "to": bool(b.attributes.get("classic_2d")),
        }
    if a.entity_type == b.entity_type == EntityType.LWPOLYLINE or (
        a.attributes.get("classic_2d") and b.attributes.get("classic_2d")
    ):
        for key, default in (
            ("closed", False),
            ("const_width", 0.0),
            ("default_start_width", 0.0),
            ("default_end_width", 0.0),
        ):
            old, new = a.attributes.get(key, default), b.attributes.get(key, default)
            if not math.isclose(old, new, abs_tol=1e-9):
                changes[key] = {"from": old, "to": new}
        old_normal = Vec3(a.attributes.get("extrusion", (0, 0, 1)))
        new_normal = Vec3(b.attributes.get("extrusion", (0, 0, 1)))
        if not old_normal.isclose(new_normal, abs_tol=1e-9):
            changes["polyline_plane"] = {"from": tuple(old_normal), "to": tuple(new_normal)}
        old_shape, new_shape = active_segments(a.attributes), active_segments(b.attributes)
        if old_shape != new_shape:
            changes["vertex_shape"] = {"from": old_shape, "to": new_shape}
    if a.entity_type == EntityType.ELLIPSE and b.entity_type == EntityType.ELLIPSE:
        changes.update(_ellipse_changes(a, b))
    if a.entity_type == b.entity_type and a.entity_type in (EntityType.TEXT, EntityType.MTEXT):
        old_record, new_record = a.attributes.get("annotation"), b.attributes.get("annotation")
        if old_record and new_record:
            old_width = annotation_width(a.entity_type.value, old_record)
            new_width = annotation_width(b.entity_type.value, new_record)
            if not widths_match(old_width, new_width):
                links = len(old_record.get("columns", {}).get("linked", []))
                changes["annotation_width"] = {
                    "from": annotation_width(a.entity_type.value, old_record, links),
                    "to": annotation_width(b.entity_type.value, new_record, links),
                }
    if a.entity_type == b.entity_type == EntityType.MTEXT and a.text_content == b.text_content:
        old_note, new_note = a.attributes.get("annotation"), b.attributes.get("annotation")
        if old_note and new_note:
            original, revised = mtext_format_key(old_note), mtext_format_key(new_note)
            if original != revised:
                changes["mtext_formatting"] = describe_mtext_format(original, revised)
    if a.text_geometry and b.text_geometry:
        old_height, new_height = a.text_geometry.height, b.text_geometry.height
        if (
            old_height is not None
            and new_height is not None
            and not math.isclose(old_height, new_height, rel_tol=1e-12)
        ):
            changes["text_height"] = {"from": old_height, "to": new_height}
        left_angle, right_angle = a.text_geometry.rotation, b.text_geometry.rotation
        if abs(math.remainder(left_angle - right_angle, 360.0)) > 0.01:
            changes["text_rotation"] = {"from": left_angle, "to": right_angle}
    for key in ("radius", "ratio", "start_angle", "end_angle", "insert_rotation"):
        left, right = a.attributes.get(key), b.attributes.get(key)
        if left == right:
            continue
        if isinstance(left, (int, float)) and isinstance(right, (int, float)):
            if key in ("start_angle", "end_angle", "insert_rotation"):
                if abs(math.remainder(left - right, 360.0)) <= 1e-6:
                    continue
            elif key == "ratio":
                if math.isclose(left, right):
                    continue
            elif math.isclose(left, right, abs_tol=1e-6):
                continue
        changes[key] = {"from": left, "to": right}
    angles = ("start_angle", "end_angle")
    if all(isinstance(s.attributes.get(k), (int, float)) for s in (a, b) for k in angles):
        old_span = arc_angle_span_deg(*(a.attributes[k] for k in angles))
        new_span = arc_angle_span_deg(*(b.attributes[k] for k in angles))
        # Equivalent individual bearings can still describe a full turn versus an empty arc.
        if not math.isclose(old_span, new_span, abs_tol=1e-6):
            for k in angles:
                if a.attributes[k] != b.attributes[k]:
                    changes[k] = {"from": a.attributes[k], "to": b.attributes[k]}
    return changes


def _describe_modifications(
    m_snap: GeometrySnapshot, r_snap: GeometrySnapshot
) -> dict[str, object]:
    """Build a dict describing what changed between master and revision."""
    mods: dict[str, object] = {}

    if m_snap.text_content != r_snap.text_content:
        mods["text_content"] = {
            "from": m_snap.text_content,
            "to": r_snap.text_content,
        }

    if m_snap.matching_block_name != r_snap.matching_block_name:
        mods["block_name"] = {
            "from": m_snap.block_name,
            "to": r_snap.block_name,
        }

    if len(m_snap.points) != len(r_snap.points):
        mods["point_count"] = {
            "from": len(m_snap.points),
            "to": len(r_snap.points),
        }
    else:
        changed_points = []
        for i, (mp, rp) in enumerate(zip(m_snap.points, r_snap.points, strict=True)):
            dist_sq = (mp.x - rp.x) ** 2 + (mp.y - rp.y) ** 2
            if mp.z is not None and rp.z is not None:
                dist_sq += (mp.z - rp.z) ** 2
            dist = math.sqrt(dist_sq)
            if dist > 1e-6:
                changed_points.append(i)
        if changed_points:
            mods["changed_point_indices"] = changed_points

    mods.update(_geometry_changes(m_snap, r_snap))

    # Report block ATTRIB text changes
    m_attribs = m_snap.attributes.get("attribs", {})
    r_attribs = r_snap.attributes.get("attribs", {})
    if m_attribs != r_attribs:
        attrib_changes = {}
        all_keys = set(m_attribs) | set(r_attribs)
        for key in sorted(all_keys):
            mv = m_attribs.get(key)
            rv = r_attribs.get(key)
            if mv != rv:
                attrib_changes[key] = {"from": mv, "to": rv}
        if attrib_changes:
            mods["attribs"] = attrib_changes

    return mods
