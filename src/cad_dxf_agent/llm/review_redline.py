"""Locate, preview and independently replay one source-bound native edit."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel, TypeAdapter

from ..core.dxf_reader import load_dxf
from ..core.edit_engine import EditEngine
from ..core.pdf_markups import PageMarkups, read_page_markups
from ..core.pdf_measure import read_evidence_json
from ..core.plan_converter import drawing_digest
from ..core.redline_location import (
    ControlPairs,
    ManualLocation,
    RedlineLocation,
    locate_redline,
    locate_redline_snapshot,
)
from ..core.review import MAX_SOURCE, check_files, operation
from ..core.review_jobs import MAX_REGISTRATION_PAIRS, RedlineRequest
from ..core.sheet_manifest import drawing_snapshot
from ..llm.redline import (
    ManualRedlinePreview,
    RedlinePreview,
    RegisteredRedlinePreview,
    preview_redline,
)
from ..models.config_schema import RuleConfig
from ..settings import settings

Preview = ManualRedlinePreview | RegisteredRedlinePreview | RedlinePreview


class AppliedRedline(BaseModel):
    preview: Preview
    output_sha256: str
    affected_handle: str


def _apply(preview: Preview, drawing: Path, output: Path) -> AppliedRedline:
    if preview.status != "ready" or preview.operation is None:
        raise ValueError("The markup needs review and has no approved operation to apply.")
    if output.suffix.lower() != ".dxf":
        raise ValueError("Choose a new .dxf output path.")
    engine = EditEngine(drawing, RuleConfig(protected_layers=settings.protected_layers))
    result = engine.apply_operation(preview.operation)
    if not result.success or not result.entity_handle:
        raise ValueError(result.description)
    with TemporaryDirectory(dir=output.parent) as directory:
        staged = engine.save(Path(directory) / "edited.dxf")
        receipt = AppliedRedline(
            preview=preview,
            output_sha256=drawing_digest(staged),
            affected_handle=result.entity_handle,
        )
        os.link(staged, output)
    return receipt


def _selected_controls(request: RedlineRequest) -> ControlPairs | ManualLocation | None:
    if request.registration is None:
        return request.controls
    if request.controls is not None:
        raise ValueError("Choose saved registration or individual point pairs.")
    saved = read_evidence_json(request.registration)
    if not isinstance(saved, dict) or (
        saved.get("schema_version"),
        saved.get("registration_method"),
    ) != (2, "reviewer_points"):
        raise ValueError("Choose a saved manual comment location JSON.")
    location = ManualLocation.model_validate(saved)
    if len(location.controls) > MAX_REGISTRATION_PAIRS:
        raise ValueError(f"Supply at most {MAX_REGISTRATION_PAIRS} registration controls.")
    return location


@operation
def review_redline(
    request: RedlineRequest,
) -> Preview | AppliedRedline | ManualLocation | RedlineLocation:
    check_files(request.pdf, request.drawing, limit=MAX_SOURCE)
    check_files(request.registration, request.approve)
    if request.drawing.suffix.lower() != ".dxf":
        raise ValueError("Supply the original native DXF for edit review.")
    if request.locate:
        if (
            request.page is None
            or request.slot is None
            or any(
                value is not None
                for value in (
                    request.handle,
                    request.registered_handle,
                    request.approve,
                    request.output,
                )
            )
        ):
            raise ValueError("Location requires only the drawing, page and markup.")
        return locate_redline(
            request.pdf, request.drawing, request.page, request.slot, _selected_controls(request)
        )
    if request.handle is not None and request.registered_handle is not None:
        raise ValueError("Choose one native handle.")
    if request.approve:
        if not request.output or any(
            x is not None
            for x in (
                request.page,
                request.slot,
                request.handle,
                request.registered_handle,
                request.controls,
                request.registration,
            )
        ):
            raise ValueError("Use --approve PREVIEW with --output NEW.dxf and no other selection.")
        saved = read_evidence_json(request.approve)
        previous: Preview = TypeAdapter(Preview).validate_python(saved)
        registered = isinstance(previous, (ManualRedlinePreview, RegisteredRedlinePreview))
        controls: ControlPairs | ManualLocation | None = (
            [(c.page_xy, c.model_xy) for c in previous.registration.controls]
            if isinstance(previous, ManualRedlinePreview)
            else None
        )
        if isinstance(controls, list) and len(controls) > MAX_REGISTRATION_PAIRS:
            raise ValueError(f"Supply at most {MAX_REGISTRATION_PAIRS} registration controls.")
        page, slot, handle = previous.frame.page, previous.markup.slot, previous.selected_handle
    else:
        if request.page is None or request.slot is None or request.output:
            raise ValueError(
                "Preview requires --page and --slot. Use --approve to write a new DXF."
            )
        registered = request.registered_handle is not None
        controls = _selected_controls(request)
        if controls is not None and not registered:
            raise ValueError("Use reviewer controls with --registered-handle for a manual preview.")
        page, slot, handle = (
            request.page,
            request.slot,
            request.registered_handle if registered else request.handle,
        )
    with drawing_snapshot(request.drawing) as (snapshot, digest):
        location = (
            locate_redline_snapshot(request.pdf, snapshot, digest, page, slot, controls)
            if registered
            else None
        )
        sheet = (
            PageMarkups(frame=location.frame, markups=[location.markup])
            if location
            else read_page_markups(request.pdf, page)
        )
        direct = preview_redline(
            sheet,
            slot,
            load_dxf(snapshot),
            digest,
            RuleConfig(protected_layers=settings.protected_layers),
            handle,
        )
        preview: Preview = direct
        if isinstance(location, ManualLocation):
            preview = ManualRedlinePreview.from_location(direct, location)
        elif location is not None:
            preview = RegisteredRedlinePreview.from_location(direct, location)
        if request.approve and request.output:
            if json.dumps(saved, sort_keys=True) != json.dumps(
                preview.model_dump(mode="json"), sort_keys=True
            ):
                raise ValueError(
                    "Saved preview differs from the current sources or rules. Preview again."
                )
            return _apply(preview, snapshot, request.output)
        return preview
