"""Preview one source markup or explicitly apply its replayed proposal to a new DXF."""

from __future__ import annotations

import json
import os
import sys
from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory

from ezdxf.lldxf.const import DXFError
from pydantic import BaseModel, TypeAdapter

from ..core.dxf_reader import load_dxf
from ..core.edit_engine import EditEngine
from ..core.pdf_markups import PageMarkups, read_page_markups
from ..core.plan_converter import drawing_digest
from ..core.redline_location import (
    ControlPairs,
    ManualLocation,
    locate_redline,
    locate_redline_snapshot,
)
from ..core.sheet_manifest import drawing_snapshot, save_sidecar
from ..llm.redline import (
    ManualRedlinePreview,
    RedlinePreview,
    RegisteredRedlinePreview,
    preview_redline,
)
from ..models.config_schema import RuleConfig
from ..settings import settings
from .control_points import parse_control_points
from .formatters import model_json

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
    engine = EditEngine(drawing)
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


def _selected_controls(args: Namespace) -> ControlPairs | ManualLocation | None:
    if args.registration is None:
        return parse_control_points(args.control)
    saved = json.loads(args.registration.read_bytes())
    if not isinstance(saved, dict) or (
        saved.get("schema_version"),
        saved.get("registration_method"),
    ) != (2, "reviewer_points"):
        raise ValueError("Choose a saved manual comment location JSON.")
    return ManualLocation.model_validate(saved)


def run_review_redline(args: Namespace) -> int:
    try:
        if args.drawing.suffix.lower() != ".dxf":
            raise ValueError("Supply the original native DXF for edit review.")
        if args.approve:
            if not args.output or any(
                x is not None
                for x in (
                    args.page,
                    args.slot,
                    args.handle,
                    args.registered_handle,
                    args.save_preview,
                    args.control,
                    args.registration,
                )
            ):
                raise ValueError(
                    "Use --approve PREVIEW with --output NEW.dxf and no other selection."
                )
            saved = json.loads(args.approve.read_bytes())
            previous: Preview = TypeAdapter(Preview).validate_python(saved)
            registered = isinstance(previous, (ManualRedlinePreview, RegisteredRedlinePreview))
            controls: ControlPairs | ManualLocation | None = (
                [(c.page_xy, c.model_xy) for c in previous.registration.controls]
                if isinstance(previous, ManualRedlinePreview)
                else None
            )
            page, slot, handle = previous.frame.page, previous.markup.slot, previous.selected_handle
        else:
            if args.page is None or args.slot is None or args.output:
                raise ValueError(
                    "Preview requires --page and --slot. Use --approve to write a new DXF."
                )
            registered = args.registered_handle is not None
            controls = _selected_controls(args)
            if controls is not None and not registered:
                raise ValueError(
                    "Use reviewer controls with --registered-handle for a manual preview."
                )
            page, slot, handle = (
                args.page,
                args.slot,
                args.registered_handle if registered else args.handle,
            )
        with drawing_snapshot(args.drawing) as (snapshot, digest):
            location = (
                locate_redline_snapshot(args.pdf, snapshot, digest, page, slot, controls)
                if registered
                else None
            )
            sheet = (
                PageMarkups(frame=location.frame, markups=[location.markup])
                if location
                else read_page_markups(args.pdf, page)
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
            result: BaseModel = preview
            if args.approve:
                if json.dumps(saved, sort_keys=True) != json.dumps(
                    preview.model_dump(mode="json"), sort_keys=True
                ):
                    raise ValueError(
                        "Saved preview differs from the current sources or rules. Preview again."
                    )
                result = _apply(preview, snapshot, args.output)
            elif args.save_preview:
                save_sidecar(preview, args.save_preview)
        print(model_json(result))
        return 0 if preview.status == "ready" else 1
    except (ValueError, OSError, DXFError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2


def run_locate_redline(args: Namespace) -> int:
    try:
        report = locate_redline(
            args.pdf, args.drawing, args.page, args.slot, _selected_controls(args)
        )
        if args.save_report:
            save_sidecar(report, args.save_report)
        print(model_json(report))
        return 0 if report.status == "located" else 1
    except (ValueError, OSError, DXFError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2


def add_redline_command(sub) -> None:
    command = sub.add_parser(
        "review-redline", help="Review a native DXF edit sourced from a PDF comment"
    )
    command.add_argument("pdf", type=Path, help="Issued PDF with native review comments")
    command.add_argument("drawing", type=Path, help="Native DXF to review")
    command.add_argument("--page", type=int, help="One-based PDF page number")
    command.add_argument("--slot", type=int, help="Annotation slot from pdf-markups")
    selection = command.add_mutually_exclusive_group()
    selection.add_argument(
        "--registered-handle", help="Select a handle intersecting the registered comment"
    )
    selection.add_argument("--handle", help="Select the intended native DXF handle")
    command.add_argument(
        "--save-preview", type=Path, help="Save the source-bound proposal to new JSON"
    )
    command.add_argument(
        "--approve", type=Path, help="Replay and approve a previously saved preview"
    )
    command.add_argument("--output", type=Path, help="Save the approved edited copy to a new DXF")
    command.set_defaults(handler=run_review_redline)

    locate = sub.add_parser(
        "locate-redline", help="Locate a PDF comment in native model coordinates"
    )
    locate.add_argument("pdf", type=Path)
    locate.add_argument("drawing", type=Path)
    locate.add_argument("--page", type=int, required=True)
    locate.add_argument("--slot", type=int, required=True)
    locate.add_argument(
        "--save-report", type=Path, help="Save the source-bound location to new JSON"
    )
    locate.set_defaults(handler=run_locate_redline)

    for parser in (command, locate):
        source = parser.add_mutually_exclusive_group()
        source.add_argument(
            "--registration", type=Path, help="Reuse points from a saved manual comment location"
        )
        source.add_argument(
            "--control",
            action="append",
            metavar="PX,PY:MX,MY",
            help="Pair displayed sheet XY with native model XY; repeat for each point",
        )
