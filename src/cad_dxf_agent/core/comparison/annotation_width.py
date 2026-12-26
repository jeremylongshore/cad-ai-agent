"""Native annotation widths in the registered drawing units."""

from __future__ import annotations

import math

from ezdxf.entities import MText
from ezdxf.math import Matrix44, Vec3


def annotation_width(kind: str, record: dict, linked: int = 0) -> dict:
    """Read the TEXT factor or the MTEXT wrapping dimensions from a portable annotation."""
    attrs = record["dxf"]
    if kind == "TEXT":
        return {"width_factor": attrs.get("width", 1.0)}

    scale = (
        Matrix44(record["matrix"]).transform_direction((1, 0, 0)).magnitude
        if "matrix" in record
        else 1.0
    )
    width = {"wrap_width": attrs.get("width", 0.0) * scale}
    if columns := record.get("columns"):
        width.update(
            layout=[
                columns["column_type"],
                columns["count"],
                columns["auto_height"],
                columns["reversed_column_flow"],
            ],
            column_width=columns["width"] * scale,
            gutter_width=columns["gutter_width"] * scale,
            total_width=columns["total_width"] * scale,
        )
        if linked and columns["count"] == linked + 1:
            if columns["linked"]:
                ucs = MText.new(dxfattribs=attrs).ucs()
                width["offsets"] = [
                    list(ucs.from_wcs(Vec3(c["insert"])) * scale) for c in columns["linked"]
                ]
            else:
                pitch = width["column_width"] + width["gutter_width"]
                width["offsets"] = [[i * pitch, 0.0, 0.0] for i in range(1, linked + 1)]
    return width


def widths_match(left: dict, right: dict) -> bool:
    if left.keys() != right.keys() or left.get("layout") != right.get("layout"):
        return False
    for key in left:
        if key == "offsets":
            before, after = left[key], right[key]
            if len(before) != len(after) or not all(
                Vec3(a).isclose(Vec3(b), abs_tol=1e-9, rel_tol=1e-12)
                for a, b in zip(before, after, strict=True)
            ):
                return False
        elif key != "layout" and not math.isclose(left[key], right[key], rel_tol=1e-12):
            return False
    return True


def describe_width(before: dict, after: dict) -> str:
    if "width_factor" in after:
        return (
            f"Change TEXT width factor from {before['width_factor']:g} to {after['width_factor']:g}"
        )
    edits = []
    for key, label in (
        ("wrap_width", "wrapping width"),
        ("column_width", "column width"),
        ("gutter_width", "gutter width"),
        ("total_width", "total column width"),
    ):
        old, new = before.get(key), after.get(key)
        if old is None or new is None or math.isclose(old, new, rel_tol=1e-12):
            continue

        old_label = "no wrap" if key == "wrap_width" and old == 0 else f"{old:g} drawing units"
        new_label = "no wrap" if key == "wrap_width" and new == 0 else f"{new:g} drawing units"
        edits.append(f"{label} from {old_label} to {new_label}")
    if before.get("layout") != after.get("layout"):
        edits.append("incompatible column layouts")
    return "Change MTEXT " + ", ".join(edits)
