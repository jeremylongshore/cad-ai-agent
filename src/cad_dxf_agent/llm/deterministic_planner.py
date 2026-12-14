"""Deterministic planner — handles obvious operations without calling LLM.

Pattern-matches simple, unambiguous prompts like:
  - "delete entity {handle}"
  - "move {handle} by (dx, dy)"
  - "change text of {handle} to '{new_text}'"

Returns None when the prompt doesn't match any pattern (fall through to LLM).
"""

from __future__ import annotations

import math
import re

from ..models.ops_schema import ChangeSet, EditOperation, OpType

_HANDLE = r"[A-F0-9]+"
_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
_SELECTION = r"(?:the\s+)?selected(?:\s+(?:entity|entities|objects?|items?))?"
_DELETE = re.compile(
    rf"(?:delete\s+entity\s+(?P<handle>{_HANDLE})|(?:delete|remove)\s+{_SELECTION})\b", re.I
)
_MOVE = re.compile(
    rf"move\s+(?:(?P<handle>{_HANDLE})|{_SELECTION})\s+by\s*"
    rf"\(\s*(?P<dx>{_NUMBER})\s*,\s*(?P<dy>{_NUMBER})\s*\)",
    re.I,
)
_TEXT = re.compile(
    rf"""\bchange\s+text\s+of\s+(?P<handle>{_HANDLE})\s+to\s+(?P<literal>"[^"\r\n]*"|'[^'\r\n]*')""",
    re.I,
)
# A recognizable command embedded in other prose must not become a partial edit.
_COMMAND_HINT = re.compile(
    rf"\b(?:delete\s+entity\s+{_HANDLE}\b|(?:delete|remove)\s+{_SELECTION}\b|"
    rf"move\s+(?:{_HANDLE}|{_SELECTION})\s+by\s*\(|change\s+text\s+of\s+{_HANDLE}\s+to\b)",
    re.I,
)
_PREFIX = re.compile(r"^(?:please|now)\s+", re.I)
_JOIN = re.compile(
    r"\s*[,;]\s*(?:(?:and(?:\s+then)?|then)\s+)?|\s+(?:and(?:\s+then)?|then)\s+", re.I
)
_END = re.compile(r"(?:\s*,\s*please|\s+please)?\s*[.!]?", re.I)


def without_label_literals(prompt: str) -> str:
    """Keep replacement text from contributing unrelated routing keywords."""
    return _TEXT.sub("change text", prompt)


# Bound the grammar to one explicit rename. Compound edit instructions still go
# through the regular planner. Quotes allow spaces and punctuation in CAD labels.
_LABEL = r"""(?:"[^"\n]+"|'[^'\n]+'|[\w-]+)"""
_NAMED_RENAME = re.compile(
    rf"rename\s+(?:the\s+)?(?:(?:room|column|text)\s+label\s+|(?:text|label)\s+)?"
    rf"(?P<source>{_LABEL})\s+to\s+(?P<new>{_LABEL})"
    rf"(?:[.,;]\s*leave\s+(?P<keep>{_LABEL})\s+(?:as\s+drawn|unchanged))?[.!]?",
    re.IGNORECASE,
)


def named_label_request(prompt: str, drawing: dict) -> ChangeSet | None:
    """Resolve the one native label that a single explicit rename can affect."""
    match = _NAMED_RENAME.fullmatch(prompt.strip())
    # A bare pronoun or noun can refer to a selection or an earlier chat turn.
    if not match or match["source"].casefold() in {
        "it",
        "this",
        "that",
        "selected",
        "label",
        "text",
    }:
        return None

    def literal(group: str) -> str:
        value = match[group]
        return value[1:-1] if value.startswith(('"', "'")) else value

    source = literal("source")
    if match["keep"] and literal("keep") == source:
        return ChangeSet(
            clarification_required=True,
            prompt=prompt,
            message=f'Clarify whether to rename or keep "{source}".',
        )
    selected = set(drawing.get("selected_handles", []))
    matches = [
        entity
        for entity in drawing.get("entities", [])
        if entity.get("type") in {"TEXT", "MTEXT"}
        and entity.get("text") == source
        and entity.get("handle")
        and (not selected or entity["handle"] in selected)
    ]
    if len(matches) != 1 or drawing.get("entities_truncated"):
        return ChangeSet(
            prompt=prompt,
            clarification_required=True,
            message=f'Select the intended "{source}" label in the drawing and retry the rename.',
        )
    return ChangeSet(
        prompt=prompt,
        operations=[
            EditOperation(
                op_type=OpType.EDIT_TEXT,
                target_handle=matches[0]["handle"],
                target_space=matches[0].get("space", "Model"),
                params={"new_text": literal("new")},
            )
        ],
    )


def deterministic_plan(prompt: str, drawing_context: dict) -> ChangeSet | None:
    """Plan a complete sequence of native handle edits in the order requested."""
    if not _COMMAND_HINT.search(prompt):
        return None

    def clarify(message: str) -> ChangeSet:
        return ChangeSet(prompt=prompt, message=message, clarification_required=True)

    entities = {
        entity["handle"].upper(): entity
        for entity in drawing_context.get("entities", [])
        if entity.get("handle")
    }
    selected = [h.upper() for h in drawing_context.get("selected_handles", [])]
    selected_set = set(selected)
    deleted: set[str] = set()
    operations: list[EditOperation] = []
    command = _PREFIX.sub("", prompt.strip(), count=1)
    position = 0
    while True:
        params: dict = {}
        if match := _TEXT.match(command, position):
            op_type = OpType.EDIT_TEXT
            params = {"new_text": match["literal"][1:-1]}
        elif match := _MOVE.match(command, position):
            op_type = OpType.MOVE_ENTITY
            params = {"dx": float(match["dx"]), "dy": float(match["dy"])}
            if not all(math.isfinite(delta) for delta in params.values()):
                return clarify("Enter finite drawing-unit offsets for the move.")
        elif match := _DELETE.match(command, position):
            op_type = OpType.DELETE_ENTITY
        else:
            break

        handles = [match["handle"].upper()] if match["handle"] else selected
        if not handles:
            return clarify("Select the drawing entities to edit first.")
        for handle in handles:
            if selected_set and handle not in selected_set:
                return clarify(
                    f"Handle {handle} is outside your selection. Select it or clear the selection."
                )
            if handle not in entities:
                return clarify(
                    f"Select handle {handle} in the drawing or check the handle and retry."
                )
            if handle in deleted:
                return clarify(
                    f"Handle {handle} was deleted earlier in this request. Check the edit order."
                )
            entity = entities[handle]
            operations.append(
                EditOperation(
                    op_type=op_type,
                    target_handle=entity["handle"],
                    target_space=entity.get("space", "Model"),
                    params=params,
                )
            )
            if op_type == OpType.DELETE_ENTITY:
                deleted.add(handle)
        if _END.fullmatch(command, match.end()):
            revision: str | None = f"Deterministic edit: {len(operations)} operations"
            if position == 0:
                revision = None
                if match["handle"]:
                    action = op_type.value.removesuffix("_entity")
                    revision = f"Deterministic {action}: {operations[0].target_handle}"
            return ChangeSet(prompt=prompt, operations=operations, revision_label=revision)
        join = _JOIN.match(command, match.end())
        if not join:
            break
        position = join.end()

    return clarify("Enter a complete edit. Join commands with ‘then’, or submit them separately.")
