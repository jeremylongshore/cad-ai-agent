"""Convert EntityChange items into reversible RevisionOp sequences."""

from __future__ import annotations

import uuid

from ...models.cad_schema import Point2D
from ...models.comparison_schema import (
    ChangeCategory,
    ComparisonResult,
    EntityChange,
    GeometrySnapshot,
    RevisionOp,
    RevisionOpType,
)
from .annotation_width import describe_width
from .annotations import mtext_edit_payload
from .appearance import describe_appearance
from .block_definitions import block_review_note
from .block_references import array_description


def entity_change_to_ops(change: EntityChange, change_index: int) -> list[RevisionOp]:
    """Convert a single EntityChange into one or more RevisionOps.

    UNCHANGED changes produce no ops.  A single MODIFIED change may emit
    multiple ops (text + geometry + attributes).
    """
    if change.category == ChangeCategory.UNCHANGED:
        return []

    if change.category == ChangeCategory.MOVED:
        return _ops_for_moved(change, change_index)
    if change.category == ChangeCategory.REMOVED:
        return _ops_for_removed(change, change_index)
    if change.category == ChangeCategory.ADDED:
        return _ops_for_added(change, change_index)
    if change.category == ChangeCategory.MODIFIED:
        return _ops_for_modified(change, change_index)

    return []  # pragma: no cover


def comparison_result_to_ops(result: ComparisonResult) -> list[RevisionOp]:
    """Convert all changes in a ComparisonResult to RevisionOps."""
    ops: list[RevisionOp] = []
    for idx, change in enumerate(result.changes):
        ops.extend(entity_change_to_ops(change, idx))
    return ops


# --- Private helpers ---


def _make_id() -> str:
    return uuid.uuid4().hex[:8]


def _point_dict(point: Point2D) -> dict[str, float]:
    """Serialize a point without adding a null elevation to legacy payloads."""
    data = {"x": point.x, "y": point.y}
    if point.z is not None:
        data["z"] = point.z
    return data


def _snapshot_dict(snap) -> dict:
    """Serialize a GeometrySnapshot to a dict for forward/reverse payloads."""
    return {
        "handle": snap.handle,
        "entity_type": snap.entity_type.value,
        "layer": snap.layer,
        "points": [_point_dict(p) for p in snap.points],
        "text_content": snap.text_content,
        "block_name": snap.block_name,
        "attributes": dict(snap.attributes),
    }


def _ops_for_moved(change: EntityChange, change_index: int) -> list[RevisionOp]:
    assert change.master_snapshot is not None
    assert change.displacement is not None
    dx, dy, dz = change.displacement.x, change.displacement.y, change.displacement.z
    offset = f"{dx}, {dy}, {dz}" if dz else f"{dx}, {dy}"
    forward = {"dx": dx, "dy": dy}
    reverse = {"dx": -dx, "dy": -dy}
    if dz is not None:
        forward["dz"] = dz
        reverse["dz"] = -dz
    return [
        RevisionOp(
            op_id=_make_id(),
            op_type=RevisionOpType.MOVE,
            change_index=change_index,
            target_handle=change.master_snapshot.handle,
            target_layer=change.master_snapshot.layer,
            forward=forward,
            reverse=reverse,
            confidence=change.confidence,
            match_method=change.match_method,
            description=(
                f"Move {change.master_snapshot.entity_type} "
                f"on {change.master_snapshot.layer} by ({offset})"
            ),
        )
    ]


def _ops_for_removed(change: EntityChange, change_index: int) -> list[RevisionOp]:
    assert change.master_snapshot is not None
    return [
        RevisionOp(
            op_id=_make_id(),
            op_type=RevisionOpType.DELETE,
            change_index=change_index,
            target_handle=change.master_snapshot.handle,
            target_layer=change.master_snapshot.layer,
            forward={},
            reverse={"snapshot": _snapshot_dict(change.master_snapshot)},
            confidence=change.confidence,
            match_method=change.match_method,
            description=(
                f"Delete {change.master_snapshot.entity_type} on {change.master_snapshot.layer}"
            ),
        )
    ]


def _ops_for_added(change: EntityChange, change_index: int) -> list[RevisionOp]:
    assert change.revision_snapshot is not None
    snap = change.revision_snapshot
    description = f"Add {snap.entity_type} on {snap.layer}"
    if appearance := snap.attributes.get("appearance"):
        description += ". " + describe_appearance({}, appearance)
    if record := snap.attributes.get("block_definition"):
        description += f". {block_review_note(snap.block_name or '', record)}"
    return [
        RevisionOp(
            op_id=_make_id(),
            op_type=RevisionOpType.ADD,
            change_index=change_index,
            target_handle=change.revision_snapshot.handle,
            target_layer=change.revision_snapshot.layer,
            forward={"snapshot": _snapshot_dict(change.revision_snapshot)},
            reverse={},
            confidence=change.confidence,
            match_method=change.match_method,
            description=description,
        )
    ]


def _geometry_payload(snap: GeometrySnapshot, *, arc_plane: bool = False) -> dict:
    payload: dict = {"new_points": [_point_dict(p) for p in snap.points]}
    if snap.entity_type.value in ("ARC", "CIRCLE"):
        payload["extrusion"] = snap.attributes.get("extrusion", (0, 0, 1))
    if arc_plane:
        payload["start_angle"] = snap.attributes["start_angle"]
        payload["end_angle"] = snap.attributes["end_angle"]
    if snap.attributes.get("classic_2d"):
        payload["polyline"] = {
            key: snap.attributes[key]
            for key in (
                "classic_2d",
                "closed",
                "extrusion",
                "default_start_width",
                "default_end_width",
                "vertex_shape",
            )
        }
    if snap.entity_type.value == "LWPOLYLINE" and "closed" in snap.attributes:
        payload["polyline"] = {
            "closed": snap.attributes["closed"],
            "extrusion": snap.attributes.get("extrusion", (0, 0, 1)),
            "const_width": snap.attributes.get("const_width", 0.0),
            "vertex_shape": snap.attributes.get("vertex_shape", []),
        }
    return payload


def _ops_for_modified(change: EntityChange, change_index: int) -> list[RevisionOp]:
    assert change.master_snapshot is not None
    assert change.revision_snapshot is not None
    mods = change.modifications or {}
    ops: list[RevisionOp] = []

    if "appearance" in mods:
        appearance = mods["appearance"]
        ops.append(
            RevisionOp(
                op_id=_make_id(),
                op_type=RevisionOpType.MODIFY_ATTRIBUTES,
                change_index=change_index,
                target_handle=change.master_snapshot.handle,
                target_layer=change.master_snapshot.layer,
                forward={"appearance": appearance["to"]},
                reverse={"appearance": appearance["from"]},
                confidence=change.confidence,
                match_method=change.match_method,
                description="Change appearance: "
                + describe_appearance(appearance["from"], appearance["to"]),
            )
        )

    if "block_definition" in mods:
        master, revised = change.master_snapshot, change.revision_snapshot
        definition = revised.attributes["block_definition"]
        axes = ("xscale", "yscale", "zscale")
        description = (
            f"Use revision definition of {revised.block_name} for instance {master.handle}"
        )
        if "error" in definition:
            description += f". {definition['error']}"
        ops.append(
            RevisionOp(
                op_id=_make_id(),
                op_type=RevisionOpType.MODIFY_ATTRIBUTES,
                change_index=change_index,
                target_handle=master.handle,
                target_layer=master.layer,
                forward={
                    "block_definition": definition,
                    **{
                        axis: revised.attributes.get(f"insert_{axis}", 1)
                        * definition.get("scale", 1)
                        for axis in axes
                    },
                },
                reverse={
                    "name": master.block_name,
                    **{axis: master.attributes.get(f"insert_{axis}", 1) for axis in axes},
                },
                confidence=change.confidence,
                match_method=change.match_method,
                description=description,
            )
        )
    if change.displacement:
        ops.extend(_ops_for_moved(change, change_index))
    if "block_array" in mods:
        grid = mods["block_array"]
        snap = change.master_snapshot
        ops.append(
            RevisionOp(
                op_id=_make_id(),
                op_type=RevisionOpType.MODIFY_ATTRIBUTES,
                change_index=change_index,
                target_handle=snap.handle,
                target_layer=snap.layer,
                forward=grid["to"],
                reverse=grid["from"],
                confidence=change.confidence,
                match_method=change.match_method,
                description=(
                    f"Change {snap.block_name} array {snap.handle} from "
                    f"{array_description(grid['from'])} to {array_description(grid['to'])}"
                ),
            )
        )

    if "annotation_width" in mods:
        width = mods["annotation_width"]
        snap = change.master_snapshot
        ops.append(
            RevisionOp(
                op_id=_make_id(),
                op_type=RevisionOpType.MODIFY_ATTRIBUTES,
                change_index=change_index,
                target_handle=snap.handle,
                target_layer=snap.layer,
                forward={"annotation_width": width["to"]},
                reverse={"annotation_width": width["from"]},
                confidence=change.confidence,
                match_method=change.match_method,
                description=describe_width(width["from"], width["to"]),
            )
        )

    if "text_height" in mods:
        height = mods["text_height"]
        snap = change.master_snapshot
        field = "char_height" if snap.entity_type.value == "MTEXT" else "height"
        ops.append(
            RevisionOp(
                op_id=_make_id(),
                op_type=RevisionOpType.MODIFY_ATTRIBUTES,
                change_index=change_index,
                target_handle=snap.handle,
                target_layer=snap.layer,
                forward={field: height["to"]},
                reverse={field: height["from"]},
                confidence=change.confidence,
                match_method=change.match_method,
                description=(
                    f"Change {snap.entity_type.value} base height on {snap.layer} "
                    f"from {height['from']:g} to {height['to']:g} drawing units"
                ),
            )
        )

    # Text modification
    if "text_content" in mods or "mtext_formatting" in mods:
        forward = {"new_text": change.revision_snapshot.text_content}
        reverse = {"new_text": change.master_snapshot.text_content}
        description = mods.get("mtext_formatting") or (
            f"Change text from {reverse['new_text']!r} to {forward['new_text']!r}"
        )
        for payload, snap in (
            (forward, change.revision_snapshot),
            (reverse, change.master_snapshot),
        ):
            if snap.entity_type.value == "MTEXT" and (record := snap.attributes.get("annotation")):
                payload.update(
                    mtext_edit_payload(
                        record, change.master_snapshot.attributes.get("annotation", {})
                    )
                )
        ops.append(
            RevisionOp(
                op_id=_make_id(),
                op_type=RevisionOpType.MODIFY_TEXT,
                change_index=change_index,
                target_handle=change.master_snapshot.handle,
                target_layer=change.master_snapshot.layer,
                forward=forward,
                reverse=reverse,
                confidence=change.confidence,
                match_method=change.match_method,
                description=description,
            )
        )

    # Geometry modification (point changes)
    geom_keys = {
        "point_count",
        "changed_point_indices",
        "closed",
        "const_width",
        "default_start_width",
        "default_end_width",
        "polyline_mode",
        "vertex_shape",
        "polyline_plane",
        "circle_plane",
        "arc_plane",
    }
    if geom_keys & mods.keys():
        ops.append(
            RevisionOp(
                op_id=_make_id(),
                op_type=RevisionOpType.MODIFY_GEOMETRY,
                change_index=change_index,
                target_handle=change.master_snapshot.handle,
                target_layer=change.master_snapshot.layer,
                forward=_geometry_payload(change.revision_snapshot, arc_plane="arc_plane" in mods),
                reverse=_geometry_payload(change.master_snapshot, arc_plane="arc_plane" in mods),
                confidence=change.confidence,
                match_method=change.match_method,
                description=f"Modify geometry on {change.master_snapshot.layer}",
            )
        )

    # Attribute modifications (radius, angles, etc.)
    attrib_keys = {
        "radius",
        "thickness",
        "start_angle",
        "end_angle",
        "ratio",
        "major_axis",
        "extrusion",
        "start_param",
        "end_param",
        "text_rotation",
        "insert_rotation",
    }
    found_attribs = attrib_keys & mods.keys()
    if "arc_plane" in mods:
        found_attribs.difference_update({"start_angle", "end_angle"})
    if found_attribs:
        native_keys = {"text_rotation": "rotation", "insert_rotation": "rotation"}
        fwd = {native_keys.get(k, k): mods[k]["to"] for k in found_attribs}
        rev = {native_keys.get(k, k): mods[k]["from"] for k in found_attribs}
        ops.append(
            RevisionOp(
                op_id=_make_id(),
                op_type=RevisionOpType.MODIFY_ATTRIBUTES,
                change_index=change_index,
                target_handle=change.master_snapshot.handle,
                target_layer=change.master_snapshot.layer,
                forward=fwd,
                reverse=rev,
                confidence=change.confidence,
                match_method=change.match_method,
                description=(
                    f"Modify attributes ({', '.join(sorted(found_attribs))}) "
                    f"on {change.master_snapshot.layer}"
                ),
            )
        )

    return ops
