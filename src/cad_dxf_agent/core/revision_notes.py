"""AI revision notes — deterministic note generation from applied operations."""

from __future__ import annotations

import logging
import math
from collections.abc import Iterator
from pathlib import Path

import ezdxf
from ezdxf import bbox
from ezdxf.lldxf.const import DXF12
from ezdxf.lldxf.encoding import encode

from ..models.cad_schema import DrawingUnit
from ..models.config_schema import RevisionNoteConfig
from ..models.ops_schema import AppliedChange, OpType
from ..otel import get_tracer
from .units import drawing_unit_from_document

logger = logging.getLogger(__name__)
tracer = get_tracer(__name__)


def generate_note_text(
    changes: list[AppliedChange],
    config: RevisionNoteConfig,
    *,
    drawing_unit: DrawingUnit = DrawingUnit.UNITLESS,
) -> str:
    """Generate deterministic revision note text from applied changes.

    Never uses LLM output — text is built from operation metadata.
    """
    prefix = f"{config.prefix} {config.revision_number}"

    if not changes:
        return f"{prefix} - No changes applied"

    successful = [c for c in changes if c.success]
    if not successful:
        return f"{prefix} - No successful changes"

    summaries = []
    for change in successful:
        summary = _summarize_change(change, drawing_unit)
        if summary:
            summaries.append(summary)

    if not summaries:
        return f"{prefix} - {len(successful)} operation(s) applied"

    if len(summaries) == 1:
        return f"{prefix} - {summaries[0]}"

    # Multiple changes: combine concisely
    return f"{prefix} - {'; '.join(summaries)}"


def insert_revision_note(
    dxf_path: str | Path,
    output_path: str | Path,
    changes: list[AppliedChange],
    config: RevisionNoteConfig,
    *,
    layout_name: str = "Model",
) -> str:
    """Insert a revision note into a DXF file on the dedicated AI_REV_NOTES layer.

    Operates on an already-edited DXF (post-apply). Saves to output_path.
    When ``layout_name`` is provided and is not "Model", the note is inserted
    into the named paper space layout instead of model space.
    Returns the note text that was inserted.
    """
    with tracer.start_as_current_span("cad.revision_note") as span:
        span.set_attribute("cad.revision.layer", config.layer_name)
        span.set_attribute("cad.revision.layout", layout_name)

        doc = ezdxf.readfile(str(dxf_path))

        # Resolve target layout (BaseLayout is the common type for both)
        target: ezdxf.layouts.BaseLayout
        if layout_name == "Model":
            target = doc.modelspace()
        else:
            try:
                target = doc.layouts.get(layout_name)
            except KeyError:
                logger.warning(
                    "Layout %r not found, falling back to model space",
                    layout_name,
                )
                target = doc.modelspace()

        # Ensure the notes layer exists
        if config.layer_name not in doc.layers:
            doc.layers.add(config.layer_name, color=7)

        note_text = generate_note_text(
            changes, config, drawing_unit=drawing_unit_from_document(doc)
        )

        x, y = _note_anchor(target, config)
        if doc.dxfversion <= DXF12:
            for line_number, line in enumerate(_r12_note_lines(note_text, doc.output_encoding)):
                target.add_text(
                    line,
                    dxfattribs={
                        "layer": config.layer_name,
                        "insert": (x, y - line_number * 1.5 * config.text_height),
                        "height": config.text_height,
                    },
                )
        else:
            target.add_mtext(
                note_text,
                dxfattribs={
                    "layer": config.layer_name,
                    "insert": (x, y),
                    "char_height": config.text_height,
                },
            )

        doc.saveas(str(output_path))
        logger.info(
            "Inserted revision note on layer %s in %s: %s",
            config.layer_name,
            layout_name,
            note_text,
        )
        return note_text


def _note_anchor(
    layout: ezdxf.layouts.BaseLayout, config: RevisionNoteConfig
) -> tuple[float, float]:
    if config.anchor_point is not None:
        return config.anchor_point.x, config.anchor_point.y
    if layout.is_modelspace:
        note_layer = config.layer_name.casefold()
        geometry = (entity for entity in layout if entity.dxf.layer.casefold() != note_layer)
        bounds = bbox.extents(geometry, fast=True)
        if bounds.has_data:
            return bounds.extmin.x, bounds.extmin.y - 2 * config.text_height
    return 0.0, -50.0


def _r12_note_lines(text: str, encoding: str) -> Iterator[str]:
    """Keep each legacy TEXT value within 255 encoded bytes, including DXF escapes."""
    for paragraph in text.splitlines():
        start = 0
        size = 0
        for index, char in enumerate(paragraph):
            char_size = len(encode(char, encoding))
            if size + char_size > 255:
                yield paragraph[start:index]
                start, size = index, 0
            size += char_size
        yield paragraph[start:]


def _summarize_change(change: AppliedChange, drawing_unit: DrawingUnit) -> str:
    """Generate a concise summary for a single applied change."""
    op = change.operation

    if op.op_type == OpType.MOVE_ENTITY:
        dx = op.params.get("dx", 0)
        dy = op.params.get("dy", 0)
        space = change.entity_space or op.target_space
        unit = drawing_unit.name.lower().replace("_", " ")
        if space.casefold() != "model":
            unit = "layout units"
        elif drawing_unit == DrawingUnit.UNITLESS:
            unit = "drawing units"
        distance = math.hypot(dx, dy)
        return f"Moved entity (dx {dx}, dy {dy}), distance {distance:.12g} ({unit})"

    elif op.op_type == OpType.EDIT_TEXT:
        new_text = op.params.get("new_text", "")
        truncated = new_text[:30] + "..." if len(new_text) > 30 else new_text
        return f"Updated text to '{truncated}'"

    elif op.op_type == OpType.DELETE_ENTITY:
        return "Deleted entity"

    elif op.op_type == OpType.ADD_BLOCK:
        block_name = op.params.get("block_name", "unknown")
        return f"Inserted block {block_name}"

    elif op.op_type == OpType.ROTATE_ENTITY:
        angle = op.params.get("angle", 0)
        return f"Rotated entity {angle}\u00b0"

    elif op.op_type == OpType.COPY_ENTITY:
        dx = op.params.get("dx", 0)
        dy = op.params.get("dy", 0)
        return f"Copied entity with offset ({dx}, {dy})"

    elif op.op_type == OpType.SCALE_ENTITY:
        factor = op.params.get("factor", 1.0)
        return f"Scaled entity {factor}x"

    elif op.op_type == OpType.MIRROR_ENTITY:
        axis = op.params.get("axis", "x")
        value = op.params.get("value", 0)
        return f"Mirrored entity across {axis}={value}"

    elif op.op_type == OpType.ADD_LINE:
        start = op.params.get("start", {})
        end = op.params.get("end", {})
        return (
            f"Added line ({start.get('x', 0)}, {start.get('y', 0)}) "
            f"to ({end.get('x', 0)}, {end.get('y', 0)})"
        )

    elif op.op_type == OpType.ADD_POLYLINE:
        pts = op.params.get("points", [])
        closed = op.params.get("closed", False)
        return f"Added {'closed ' if closed else ''}polyline with {len(pts)} points"

    elif op.op_type == OpType.ADD_CIRCLE:
        center = op.params.get("center", {})
        radius = op.params.get("radius", 0)
        return f"Added circle at ({center.get('x', 0)}, {center.get('y', 0)}) r={radius}"

    elif op.op_type == OpType.ADD_ARC:
        center = op.params.get("center", {})
        radius = op.params.get("radius", 0)
        start_angle = op.params.get("start_angle", 0)
        end_angle = op.params.get("end_angle", 0)
        return (
            f"Added arc r={radius:.2f} "
            f"@({center.get('x', 0):.2f}, {center.get('y', 0):.2f}) "
            f"{start_angle:.1f}\u00b0-{end_angle:.1f}\u00b0"
        )

    elif op.op_type == OpType.ADD_TEXT:
        text = op.params.get("text", "")
        truncated = text[:30] + "..." if len(text) > 30 else text
        return f"Added text '{truncated}'"

    return ""
