"""Portable native text placement and style data for revision replay."""

from __future__ import annotations

import math
import re
from itertools import zip_longest
from typing import Any

from ezdxf.entities import Attrib, MText, Text, Textstyle
from ezdxf.entities.mtext import ColumnType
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
_HEIGHT_COMMAND = re.compile(r"\\\\|\\H([+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)(x?);")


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
                return match[0] if value is None or match[2] else rf"\H{float(value) * scale:.15g};"

            return [_HEIGHT_COMMAND.sub(scale_absolute_height, content) for content in contents]
    return contents


_COLUMN_BREAK = re.compile(r"\\\\|\\N")


def _split_columns(contents: list[str]) -> list[str]:
    """Expose explicit column breaks in R2018 as well as pre-R2018 linked boundaries."""
    columns = []
    for text in contents:
        start = 0
        for token in _COLUMN_BREAK.finditer(text):
            if token[0] == r"\N":
                columns.append(text[start : token.end()])
                start = token.end()
        if start < len(text) or not start:
            columns.append(text[start:])
    return columns


def mtext_format_key(record: dict) -> list[str]:
    def normalize_height(token: re.Match[str]) -> str:
        if token[1] is None:
            return token[0]
        return rf"\H{float(token[1]):.12g}{token[2]};"

    contents = mtext_columns(record)
    if record.get("columns", {}).get("column_type") == ColumnType.DYNAMIC:
        # Older DXFs can store empty linked placeholders for automatically flowed text.
        while len(contents) > 1 and not contents[-1]:
            contents.pop()
    return [_HEIGHT_COMMAND.sub(normalize_height, text) for text in _split_columns(contents)]


_FORMAT_COMMAND = re.compile(r"\\\\|\\([HhCcFfWwTtQqAaSp])[^;\\{}]*;|\\([LlOoKk])")
_FORMAT_NAMES = {
    "H": "height",
    "C": "color",
    "F": "font",
    "W": "width",
    "T": "tracking",
    "Q": "oblique angle",
    "A": "alignment",
    "S": "stacking",
    "P": "paragraph format",
    "L": "underline",
    "O": "overline",
    "K": "strike-through",
}


def _format_commands(text: str) -> dict[str, list[str]]:
    commands: dict[str, list[str]] = {}
    for match in _FORMAT_COMMAND.finditer(text):
        code = match[1] or match[2]
        if code:
            commands.setdefault(_FORMAT_NAMES[code.upper()], []).append(match[0])
    return commands


def describe_mtext_format(before: list[str], after: list[str]) -> str:
    """Show the first differing native run per column, even in long notes."""
    edits = []
    for i, (old, new) in enumerate(zip_longest(before, after), start=1):
        if old == new:
            continue
        if old is None or new is None:
            edits.append(f"column {i} {'removed' if new is None else 'added'}")
            continue
        index = next(
            (k for k, (a, b) in enumerate(zip(old, new, strict=False)) if a != b),
            min(len(old), len(new)),
        )
        start, end = max(0, index - 20), index + 32
        original, revised = _format_commands(old), _format_commands(new)
        changed = sorted(
            k for k in original.keys() | revised.keys() if original.get(k) != revised.get(k)
        )
        properties = ", ".join(changed) or "formatting scope"
        edits.append(f"column {i} ({properties}) from {old[start:end]!r} to {new[start:end]!r}")
    return "Change MTEXT inline formatting in " + ", ".join(edits)


def mtext_edit_payload(record: dict, target: dict) -> dict:
    """Express a wording or formatting approval in the target's native column storage."""
    contents = mtext_columns(record)
    layout = record.get("columns", {})
    target_layout = target.get("columns", {})
    target_parts = 1 + len(target_layout.get("linked", []))
    if len(contents) != target_parts and layout.get("column_type") == ColumnType.STATIC:
        joined = "".join(contents)
        parts = _split_columns([joined])
        if len(contents) == 1 and len(parts) == target_parts:
            contents = parts
        elif target_parts == 1 and parts == contents:
            contents = [joined]
    elif len(contents) != target_parts and layout.get("column_type") == ColumnType.DYNAMIC:
        if target_parts == 1 and not any(contents[1:]):
            contents = contents[:1]
        elif len(contents) == 1 and not any(c["content"] for c in target_layout.get("linked", [])):
            contents = [*contents, *([""] * (target_parts - 1))]
    return {
        "mtext_columns": contents,
        "mtext_layout": [layout.get("column_type"), layout.get("count")],
    }
