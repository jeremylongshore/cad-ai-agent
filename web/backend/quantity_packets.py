"""Receive a portable DXF quantity review and verify it against its original drawings."""

import base64
from collections.abc import Iterator
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ValidationError
from starlette.background import BackgroundTask

from cad_dxf_agent.cli.takeoff_exports import (
    export_review_packet,
    open_quantity_packet,
    write_review_csv,
)
from cad_dxf_agent.core.takeoff_highlights import (
    HighlightRendererUnavailableError,
    SourcePreview,
    render_row_previews,
)
from cad_dxf_agent.core.takeoff_review import QuantityReview, ReviewAction, verified_source_drawings

from .workstation_uploads import MAX_UPLOAD_SIZE, copy_upload

packet_router = APIRouter(prefix="/api/quantity-packets")


class QuantitySourceView(BaseModel):
    png_base64: str
    location: str
    handles: list[str]


class QuantitySourceViews(BaseModel):
    row_id: str
    schedule_sha256: str
    before: QuantitySourceView
    after: QuantitySourceView


def received_review(
    packet: UploadFile = File(...),
    review_json: UploadFile | None = File(None),
) -> Iterator[tuple[QuantityReview, Path, Path]]:
    """Keep verified originals alive only for this operation; never populate a user's library."""
    from ezdxf.lldxf.const import DXFError

    with TemporaryDirectory(prefix="cad-received-review-") as directory:
        work = Path(directory)
        packet_path = work / "received.zip"
        copy_upload(
            packet, packet_path, 100 * 1024 * 1024, "Choose a quantity ZIP of 100 MiB or smaller."
        )
        try:
            with open_quantity_packet(packet_path, max_member_bytes=MAX_UPLOAD_SIZE) as (
                issued,
                before,
                after,
            ):
                review = issued
                if review_json is not None:
                    path = work / "continued.json"
                    copy_upload(review_json, path, MAX_UPLOAD_SIZE)
                    review = QuantityReview.model_validate_json(path.read_bytes())
                    if review.schedule_sha256 != issued.schedule_sha256:
                        raise HTTPException(
                            409, "This review belongs to a different quantity schedule."
                        )
                    if review.actions[: len(issued.actions)] != issued.actions:
                        raise HTTPException(
                            409,
                            "The continued review must retain the decisions from this packet.",
                        )
                with verified_source_drawings(issued, before, after) as (first, second):
                    yield review, first, second
        except ValidationError as exc:
            raise HTTPException(422, exc.errors(include_input=False)[0]["msg"]) from exc
        except (ValueError, DXFError) as exc:
            raise HTTPException(422, str(exc)) from exc


ReceivedReview = Annotated[tuple[QuantityReview, Path, Path], Depends(received_review)]


@packet_router.post("/review")
def continue_quantity_packet(
    source: ReceivedReview, action: str | None = Form(None)
) -> QuantityReview:
    review, _, _ = source
    if action is None:
        return review
    return review.record(ReviewAction.model_validate_json(action))


def quantity_source_views(
    review: QuantityReview, row_id: str, before: Path, after: Path
) -> QuantitySourceViews:
    def encode(view: SourcePreview) -> QuantitySourceView:
        return QuantitySourceView(
            png_base64=base64.b64encode(view.png).decode("ascii"),
            location=view.location,
            handles=view.handles,
        )

    try:
        row = review.find_row(row_id)
        first, second = render_row_previews(review, row, before, after)
    except HighlightRendererUnavailableError as exc:
        raise HTTPException(503, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return QuantitySourceViews(
        row_id=row.row_id,
        schedule_sha256=review.schedule_sha256,
        before=encode(first),
        after=encode(second),
    )


@packet_router.post("/source-views")
def packet_source_views(
    source: ReceivedReview, row_id: str = Form(..., pattern=r"^[0-9a-f]{64}$")
) -> QuantitySourceViews:
    review, before, after = source
    return quantity_source_views(review, row_id, before, after)


@packet_router.post("/csv", response_class=Response, responses={200: {"content": {"text/csv": {}}}})
def packet_spreadsheet(source: ReceivedReview) -> Response:
    return quantity_spreadsheet(source[0])


def quantity_spreadsheet(review: QuantityReview) -> Response:
    stream = StringIO(newline="")
    write_review_csv(review, stream)
    return Response(
        stream.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="quantities.csv"'},
    )


def quantity_packet_response(
    review: QuantityReview, before: Path, after: Path, *, with_manifest: bool = False
) -> FileResponse:
    directory = TemporaryDirectory(prefix="cad-quantity-packet-")
    try:
        packet = Path(directory.name) / "quantity-review.zip"
        export_review_packet(review, before, after, packet, with_manifest=with_manifest)
        return FileResponse(
            packet,
            media_type="application/zip",
            filename=packet.name,
            background=BackgroundTask(directory.cleanup),
        )
    except HighlightRendererUnavailableError as exc:
        directory.cleanup()
        raise HTTPException(503, str(exc)) from exc
    except Exception:
        directory.cleanup()
        raise


@packet_router.post(
    "/packet",
    response_class=FileResponse,
    responses={
        200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
def reissue_quantity_packet(source: ReceivedReview, with_manifest: bool = False) -> FileResponse:
    return quantity_packet_response(*source, with_manifest=with_manifest)
