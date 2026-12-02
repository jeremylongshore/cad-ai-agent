"""Deterministic planner — handles obvious operations without calling LLM.

Pattern-matches simple, unambiguous prompts like:
  - "delete entity {handle}"
  - "move {handle} by (dx, dy)"
  - "change text of {handle} to '{new_text}'"

Returns None when the prompt doesn't match any pattern (fall through to LLM).
"""

from __future__ import annotations

import logging
import re

from ..models.ops_schema import ChangeSet, EditOperation, OpType

logger = logging.getLogger(__name__)

# Patterns for deterministic operations
_DELETE_PATTERN = re.compile(
    r"delete\s+entity\s+([A-Fa-f0-9]+)\b",
    re.IGNORECASE,
)
_MOVE_PATTERN = re.compile(
    r"move\s+([A-Fa-f0-9]+)\s+by\s*\(\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*\)",
    re.IGNORECASE,
)
_EDIT_TEXT_PATTERN = re.compile(
    r"change\s+text\s+of\s+([A-Fa-f0-9]+)\s+to\s+['\"](.+?)['\"]",
    re.IGNORECASE,
)


_SELECTION = r"(?:the\s+)?selected(?:\s+(?:entity|entities|objects?|items?))?"
_NUMBER = r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))"
_SELECTED_DELETE = re.compile(rf"(?:delete|remove)\s+{_SELECTION}", re.IGNORECASE)
_SELECTED_MOVE = re.compile(
    rf"move\s+{_SELECTION}\s+by\s*\(\s*{_NUMBER}\s*,\s*{_NUMBER}\s*\)", re.IGNORECASE
)


def explicit_target_handle(prompt: str) -> str | None:
    """Return the handle named by a supported explicit edit command."""
    for pattern in (_DELETE_PATTERN, _MOVE_PATTERN, _EDIT_TEXT_PATTERN):
        if match := pattern.search(prompt):
            return match.group(1).upper()
    return None


def deterministic_plan(prompt: str, drawing_context: dict) -> ChangeSet | None:
    """Try to produce a ChangeSet without calling the LLM.

    Returns a ChangeSet for obvious operations, or None if the prompt
    doesn't match any deterministic pattern.
    """
    # Collect known handles from the drawing context
    known_handles = {e["handle"] for e in drawing_context.get("entities", []) if "handle" in e}

    selected = drawing_context.get("selected_handles", [])
    command = prompt.strip()
    move = _SELECTED_MOVE.fullmatch(command)
    if move or _SELECTED_DELETE.fullmatch(command):
        if not selected or any(handle not in known_handles for handle in selected):
            return ChangeSet(prompt=prompt, message="Select the drawing entities to edit first.")
        op_type = OpType.MOVE_ENTITY if move else OpType.DELETE_ENTITY
        params = {"dx": float(move[1]), "dy": float(move[2])} if move else {}
        return ChangeSet(
            prompt=prompt,
            operations=[
                EditOperation(op_type=op_type, target_handle=handle, params=params)
                for handle in selected
            ],
        )

    # Try delete pattern
    m = _DELETE_PATTERN.search(prompt)
    if m:
        handle = m.group(1).upper()
        if handle in known_handles:
            logger.info("Deterministic delete matched")
            return ChangeSet(
                prompt=prompt,
                operations=[
                    EditOperation(
                        op_type=OpType.DELETE_ENTITY,
                        target_handle=handle,
                    )
                ],
                revision_label=f"Deterministic delete: {handle}",
            )

    # Try move pattern
    m = _MOVE_PATTERN.search(prompt)
    if m:
        handle = m.group(1).upper()
        dx = float(m.group(2))
        dy = float(m.group(3))
        if handle in known_handles:
            logger.info("Deterministic move matched")
            return ChangeSet(
                prompt=prompt,
                operations=[
                    EditOperation(
                        op_type=OpType.MOVE_ENTITY,
                        target_handle=handle,
                        params={"dx": dx, "dy": dy},
                    )
                ],
                revision_label=f"Deterministic move: {handle}",
            )

    # Try edit text pattern
    m = _EDIT_TEXT_PATTERN.search(prompt)
    if m:
        handle = m.group(1).upper()
        new_text = m.group(2)
        if handle in known_handles:
            logger.info("Deterministic text edit matched")
            return ChangeSet(
                prompt=prompt,
                operations=[
                    EditOperation(
                        op_type=OpType.EDIT_TEXT,
                        target_handle=handle,
                        params={"new_text": new_text},
                    )
                ],
                revision_label=f"Deterministic edit_text: {handle}",
            )

    return None
