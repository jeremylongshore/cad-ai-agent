"""Portable native text placement and style data for revision replay."""

from __future__ import annotations

import math
import re
from typing import Any

from ezdxf.entities import Attrib, MText, Text, Textstyle
from ezdxf.math import Matrix44, Vec3

# Copy rendering values only. Handles and ownership belong to the target drawing.
_COMMON = {
    "insert",
    "style",
    "extrusion",
    "rotation",
    "color",
    "true_color",
    "transparency",
    "lineweight",
    "invisible",
    "color_name",
}
TEXT_FIELDS = _COMMON | {
    "height",
    "width",
    "align_point",
    "halign",
    "valign",
    "oblique",
    "text_generation_flag",
    "thickness",
}
MTEXT_FIELDS = _COMMON | {
    "char_height",
    "width",
    "defined_height",
    "attachment_point",
    "flow_direction",
    "text_direction",
    "line_spacing_style",
    "line_spacing_factor",
    "box_fill_scale",
    "bg_fill",
    "bg_fill_color",
    "bg_fill_true_color",
    "bg_fill_color_name",
    "bg_fill_transparency",
}
STYLE_FIELDS = ("font", "bigfont", "height", "width", "oblique", "generation_flags", "flags")
COLUMN_FIELDS = (
    "count",
    "auto_height",
    "reversed_column_flow",
    "defined_height",
    "width",
    "gutter_width",
    "total_width",
    "total_height",
    "heights",
)


def style_data(style: Textstyle) -> dict:
    return {
        "properties": {key: getattr(style.dxf, key) for key in STYLE_FIELDS},
        "extended_font": list(style.get_extended_font_data()),
    }


def capture_annotation(entity: Text | MText) -> dict:
    fields = MTEXT_FIELDS if isinstance(entity, MText) else TEXT_FIELDS
    record: dict[str, Any] = {
        "content": entity.text if isinstance(entity, MText) else entity.dxf.text,
        "dxf": {
            key: list(value) if isinstance(value, Vec3) else value
            for key, value in entity.dxfattribs().items()
            if key in fields
        },
    }
    if isinstance(entity, MText) and (columns := entity.columns) is not None:
        record["columns"] = {
            **{key: getattr(columns, key) for key in COLUMN_FIELDS},
            "column_type": int(columns.column_type),
            "linked": [
                {"insert": list(link.dxf.insert), "content": link.text}
                for link in columns.linked_columns
            ],
        }
    if entity.doc and entity.dxf.style in entity.doc.styles:
        record["style"] = style_data(entity.doc.styles.get(entity.dxf.style))
    return record


def capture_block_label(attrib: Attrib) -> dict:
    """Store instance text independently of its block's ATTDEF defaults."""
    multiline = attrib.has_embedded_mtext_entity
    record = capture_annotation(attrib.virtual_mtext_entity() if multiline else attrib)
    if multiline and attrib.doc and attrib.dxf.style in attrib.doc.styles:
        record["style"] = style_data(attrib.doc.styles.get(attrib.dxf.style))
    return {
        "tag": attrib.dxf.tag,
        "layer": attrib.dxf.layer,
        "kind": "MTEXT" if multiline else "TEXT",
        "properties": {
            k: v
            for k, v in attrib.dxfattribs().items()
            if k in {"flags", "field_length", "lock_position"}
        },
        "annotation": record,
    }


def _transformed_annotation(record: dict, matrix: Matrix44) -> dict:
    prior = Matrix44(record["matrix"]) if "matrix" in record else Matrix44()
    return {**record, "matrix": list(prior @ matrix)}


def transform_annotations(attributes: dict, matrix: Matrix44) -> None:
    """Compose transforms on snapshot copies, leaving native OCS coordinates intact."""
    if "annotation" in attributes:
        attributes["annotation"] = _transformed_annotation(attributes["annotation"], matrix)
    if "block_labels" in attributes:
        attributes["block_labels"] = [
            {**label, "annotation": _transformed_annotation(label["annotation"], matrix)}
            for label in attributes["block_labels"]
        ]


# Consume escaped backslashes so literal text such as "\\H2;" is preserved.
_INLINE_HEIGHT = re.compile(r"\\\\|\\H([+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?);")


def mtext_columns(record: dict) -> list[str]:
    """Native wording and inline formatting in the registered drawing units."""
    contents = [
        record["content"],
        *(c["content"] for c in record.get("columns", {}).get("linked", [])),
    ]
    if "matrix" in record:
        scale = Matrix44(record["matrix"]).transform_direction((0, 0, 1)).magnitude
        if not math.isclose(scale, 1, rel_tol=1e-12):

            def scale_absolute_height(match: re.Match[str]) -> str:
                value = match.group(1)
                return match[0] if value is None else rf"\H{float(value) * scale:.15g};"

            return [_INLINE_HEIGHT.sub(scale_absolute_height, content) for content in contents]
    return contents
