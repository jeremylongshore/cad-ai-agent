"""Portable properties of a native block instance, separate from its definition."""

import math
from typing import Any

from ezdxf.entities import Insert

from .annotations import capture_block_label

INSTANCE_FIELDS = (
    "row_count",
    "column_count",
    "row_spacing",
    "column_spacing",
    "color",
    "true_color",
    "invisible",
    "lineweight",
    "transparency",
)


def array_change(before: dict, after: dict) -> dict | None:
    defaults = {"row_count": 1, "column_count": 1, "row_spacing": 0.0, "column_spacing": 0.0}
    old = {key: before.get(key, default) for key, default in defaults.items()}
    new = {key: after.get(key, default) for key, default in defaults.items()}
    # Zero spacing collapses a dimension to one placement, even when the native
    # count exceeds one. A small nonzero spacing must remain distinguishable.
    if all(math.isclose(old[key], new[key], rel_tol=1e-12) for key in defaults):
        return None
    return {"from": old, "to": new}


def array_description(grid: dict) -> str:
    rows, columns = grid["row_count"], grid["column_count"]
    row_step, col_step = grid["row_spacing"], grid["column_spacing"]
    count = (rows if row_step else 1) * (columns if col_step else 1)
    noun = "placement" if count == 1 else "placements"
    return f"{rows} x {columns} (spacing {row_step:g} x {col_step:g}, {count} {noun})"


def block_instance_properties(entity: Insert) -> dict[str, Any]:
    props = {key: entity.dxf.get(key) for key in INSTANCE_FIELDS if entity.dxf.hasattr(key)}
    props["insert_zscale"] = entity.dxf.zscale
    props["extrusion"] = tuple(entity.dxf.extrusion)
    if entity.attribs:
        props["block_labels"] = [capture_block_label(a) for a in entity.attribs]
        props["attribs"] = {a.dxf.tag: a.dxf.text for a in entity.attribs if a.dxf.tag}
    return props
