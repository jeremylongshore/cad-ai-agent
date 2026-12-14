"""Resolve an issued PDF comment against an independent native DXF snapshot."""

from __future__ import annotations

import math
import re
from typing import Generic, Literal, Self, TypeVar

from pydantic import BaseModel, Field

from ..core.pdf_markups import PageMarkups, PdfMarkup
from ..core.redline_location import ManualLocation, RedlineLocation
from ..core.validators import validate_changeset
from ..models.cad_schema import DrawingContext, EntityRef, EntityType, Point2D
from ..models.config_schema import RuleConfig
from ..models.ops_schema import ChangeSet, EditOperation, OpType
from ..models.pdf_page import PageFrame
from .deterministic_planner import deterministic_plan, named_label_request, parse_label_rename

_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_POINT = rf"\(\s*({_NUMBER})\s*,\s*({_NUMBER})\s*\)"
_ADD_LINE = re.compile(
    rf'add\s+line\s+from\s*{_POINT}\s+to\s*{_POINT}\s+on\s+layer\s+"([^"\r\n]+)"[.]?',
    re.IGNORECASE,
)


class NativeTarget(BaseModel):
    handle: str
    entity_type: EntityType
    layer: str
    space: str
    text_content: str | None
    anchor: Point2D | None

    @classmethod
    def from_entity(cls, entity: EntityRef) -> NativeTarget:
        return cls(
            handle=entity.handle,
            entity_type=entity.entity_type,
            layer=entity.layer,
            space=entity.space,
            text_content=entity.text_content,
            anchor=entity.world_insert_point,
        )


class _PreviewFields(BaseModel):
    schema_version: int
    frame: PageFrame
    markup: PdfMarkup
    drawing_sha256: str
    model_unit: str
    selected_handle: str | None
    status: Literal["needs_review", "ready"] = "needs_review"
    candidates: list[NativeTarget] = Field(default_factory=list)
    operation: EditOperation | None = None
    messages: list[str] = Field(default_factory=list)


class RedlinePreview(_PreviewFields):
    schema_version: Literal[1] = 1


_Registration = TypeVar("_Registration", RedlineLocation, ManualLocation)


class _RegisteredPreview(_PreviewFields, Generic[_Registration]):
    registration: _Registration

    @classmethod
    def from_location(cls, preview: RedlinePreview, location: _Registration) -> Self:
        registered = cls(**preview.model_dump(exclude={"schema_version"}), registration=location)
        if not any(t.handle == preview.selected_handle for t in location.targets):
            registered.messages = ["The selected handle does not intersect the registered comment."]
        elif preview.operation and preview.operation.target_handle != preview.selected_handle:
            registered.messages = [
                "This comment does not request an edit to the selected native target."
            ]
        else:
            return registered
        registered.status = "needs_review"
        registered.operation = None
        return registered


class RegisteredRedlinePreview(_RegisteredPreview[RedlineLocation]):
    schema_version: Literal[2] = 2


class ManualRedlinePreview(_RegisteredPreview[ManualLocation]):
    schema_version: Literal[3] = 3


def _line_proposal(match: re.Match[str], drawing: DrawingContext) -> ChangeSet:
    x1, y1, x2, y2 = (float(match[i]) for i in range(1, 5))
    layer = next(
        (row.name for row in drawing.layers if row.name.casefold() == match[5].casefold()), None
    )
    if layer is None:
        return ChangeSet(message=f'Layer "{match[5]}" is missing from the native drawing.')
    if not all(map(math.isfinite, (x1, y1, x2, y2))) or (x1, y1) == (x2, y2):
        return ChangeSet(message="Specify two distinct, finite model-space endpoints.")
    return ChangeSet(
        operations=[
            EditOperation(
                op_type=OpType.ADD_LINE,
                target_layer=layer,
                params={"start": {"x": x1, "y": y1}, "end": {"x": x2, "y": y2}},
            )
        ]
    )


def preview_redline(
    sheet: PageMarkups,
    slot: int,
    drawing: DrawingContext,
    digest: str,
    rules: RuleConfig,
    handle: str | None = None,
) -> RedlinePreview:
    markup = next((mark for mark in sheet.markups if mark.slot == slot), None)
    if markup is None:
        raise ValueError(f"Page {sheet.frame.page} has no visible review markup at slot {slot}.")
    selected = handle.upper() if handle else None
    report = RedlinePreview(
        frame=sheet.frame,
        markup=markup,
        drawing_sha256=digest,
        model_unit=drawing.drawing_unit.name.lower(),
        selected_handle=selected,
    )
    if markup.region is None:
        report.messages.append("The markup has no visible source rectangle on this page.")
        return report
    if selected and drawing.index.get_by_handle(selected) is None:
        report.messages.append(f"Handle {selected} is missing from the native drawing.")
        return report

    comment = markup.contents.strip()
    line = _ADD_LINE.fullmatch(comment)
    changes: ChangeSet | None
    if line:
        if selected:
            report.messages.append(
                "A line placement requires coordinates and has no target handle."
            )
            return report
        changes = _line_proposal(line, drawing)
    else:
        rename = parse_label_rename(comment)
        entities = drawing.entities
        if rename:
            entities = [
                e
                for e in entities
                if e.entity_type in (EntityType.TEXT, EntityType.MTEXT)
                and e.text_content == rename[0]
            ]
            report.candidates = [NativeTarget.from_entity(e) for e in entities]
        planner_input = {
            "selected_handles": [selected] if selected else [],
            "entities": [
                {
                    "handle": e.handle,
                    "type": e.entity_type.value,
                    "text": e.text_content,
                    "space": e.space,
                }
                for e in entities
            ],
        }
        changes = (
            named_label_request(comment, planner_input)
            if rename
            else deterministic_plan(comment, planner_input)
        )
    if changes is None or len(changes.operations) != 1:
        report.messages.append(
            (changes.message if changes else None)
            or "Review this comment manually. Specify one rename, XY move or line placement."
        )
        return report
    op = changes.operations[0]
    if op.op_type not in (OpType.EDIT_TEXT, OpType.MOVE_ENTITY, OpType.ADD_LINE):
        report.messages.append("This comment requests an unsupported redline operation.")
        return report
    if op.target_handle:
        target = drawing.index.get_by_handle(op.target_handle)
        if target is None:
            raise ValueError("The proposed native target could not be resolved.")
        report.candidates = [NativeTarget.from_entity(target)]
        if op.op_type == OpType.EDIT_TEXT and target.entity_type not in (
            EntityType.TEXT,
            EntityType.MTEXT,
        ):
            report.messages.append(
                f"Handle {target.handle} is {target.entity_type.value} and has no editable label."
            )
            return report
    validation = validate_changeset(changes, drawing, rules)
    report.messages = [issue.message for issue in validation.issues]
    if validation.valid:
        report.status = "ready"
        report.operation = op
    return report
