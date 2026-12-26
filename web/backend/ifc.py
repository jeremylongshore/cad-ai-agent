"""Read-only IFC operations. Neither models nor decisions enter the DXF session."""

from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from typing import Literal

from fastapi import HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import TypeAdapter, ValidationError

from cad_dxf_agent.bim.bcf import bcf_members
from cad_dxf_agent.bim.federation import IDENTITY, federate
from cad_dxf_agent.bim.inventory import inventory
from cad_dxf_agent.bim.inventory_worker import MAX_INPUT
from cad_dxf_agent.bim.review import MAX_REVIEW, CheckRequest, Decision, Frame, measure, replay
from cad_dxf_agent.cli.packet import publish_packet

from .workstation_uploads import copy_upload

Action = Literal["inventory", "preview", "check", "resume", "decide", "bcf"]
_frame = TypeAdapter(Frame)
_slot = BoundedSemaphore(1)


def _source(upload: UploadFile, path: Path) -> Path:
    if not (upload.filename or "").lower().endswith(".ifc"):
        raise HTTPException(422, "Choose an IFC4 .ifc file.")
    copy_upload(upload, path, MAX_INPUT, "Each IFC model must be 32 MiB or smaller.")
    return path


def coordinate(
    action: Action,
    reference: UploadFile,
    moving: UploadFile | None,
    saved: UploadFile | None,
    options: str | None,
) -> Response:
    if (moving is None) != (action == "inventory"):
        raise HTTPException(422, "Inventory takes one IFC file. Coordination takes two.")
    if (saved is not None) != (action in {"resume", "decide", "bcf"}):
        raise HTTPException(422, "Use a saved report only to resume, decide or export issues.")
    if (options is not None) != (action in {"preview", "check", "decide"}):
        raise HTTPException(422, "Check the requested IFC operation and options.")
    if find_spec("ifcopenshell") is None or (
        action not in {"inventory", "preview"} and find_spec("OCP") is None
    ):
        raise HTTPException(
            503, "Enable IFC on the API with compose.bim.yaml or install the bim-solids extra."
        )
    if not _slot.acquire(blocking=False):
        raise HTTPException(429, "Another IFC check is running. Try again when it finishes.")
    try:
        with TemporaryDirectory(prefix="cad-ifc-") as directory:
            work = Path(directory)
            fixed = _source(reference, work / "reference.ifc")
            if moving is None:
                result = inventory(fixed)
            else:
                other = _source(moving, work / "moving.ifc")
                if action == "preview":
                    frame = _frame.validate_json(options or "", strict=True)
                    result = federate(
                        fixed, other, transform=IDENTITY if frame == "shared" else frame
                    )
                elif action == "check":
                    result = measure(fixed, other, CheckRequest.model_validate_json(options or ""))
                else:
                    if saved is None:
                        raise HTTPException(422, "Choose an IFC review.")
                    path = work / "saved.json"
                    copy_upload(saved, path, MAX_REVIEW, "Review JSON must be 32 MiB or smaller.")
                    decision = (
                        Decision.model_validate_json(options or "") if action == "decide" else None
                    )
                    result = replay(fixed, other, path, decision)
                    if action == "bcf":
                        package = work / "issues.bcf"
                        publish_packet(package, bcf_members(result.report), directories=True)
                        return Response(package.read_bytes(), media_type="application/zip")
            return Response(result.model_dump_json() + "\n", media_type="application/json")
    except ValidationError:
        raise HTTPException(422, "Check the frame, distances, issue and review fields.") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except OSError:
        raise HTTPException(503, "IFC processing stopped before delivery.") from None
    finally:
        _slot.release()
