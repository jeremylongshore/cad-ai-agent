"""Portable properties of a native block instance, separate from its definition."""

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


def block_instance_properties(entity: Insert) -> dict[str, Any]:
    props = {key: entity.dxf.get(key) for key in INSTANCE_FIELDS if entity.dxf.hasattr(key)}
    props["insert_zscale"] = entity.dxf.zscale
    props["extrusion"] = tuple(entity.dxf.extrusion)
    if entity.attribs:
        props["block_labels"] = [capture_block_label(a) for a in entity.attribs]
        props["attribs"] = {a.dxf.tag: a.dxf.text for a in entity.attribs if a.dxf.tag}
    return props
