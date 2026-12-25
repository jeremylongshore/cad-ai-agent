"""Read-only review of the active native drawing in a workstation session."""

from pathlib import Path

from fastapi import HTTPException
from pydantic import Field, model_validator

from cad_dxf_agent.core.review import ReviewError, ReviewRequest
from cad_dxf_agent.core.revision_table import review_table
from cad_dxf_agent.models.revision_table import Digest, Inventory, Preview, Selection


class TableRequest(ReviewRequest):
    session_id: str = Field(min_length=1, max_length=128)
    source_sha256: Digest | None = None
    selection: Selection | None = None

    @model_validator(mode="after")
    def bound_selection(self):
        if self.selection and not self.source_sha256:
            raise ValueError("Open the sheet inventory before selecting a revision row.")
        return self


def inspect_active_table(source: Path, body: TableRequest) -> Inventory | Preview:
    try:
        return review_table(source, body.selection, body.source_sha256)
    except ReviewError as exc:
        if exc.reason in {"changed", "sheet"}:
            raise HTTPException(409, str(exc)) from exc
        raise HTTPException(422, "Could not inspect the active DXF revision table.") from exc
