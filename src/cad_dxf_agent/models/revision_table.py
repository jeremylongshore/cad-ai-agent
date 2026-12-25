"""Read-only revision table inventory, template and source-bound proposal."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Kind = Literal["attributes", "text", "native", "external"]
Row = tuple[Name, Name, Name, Name]
FIELDS = ("revision", "date", "description", "initials")


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class RevisionEntry(Record):
    revision: Name
    date: Name
    description: Name
    initials: Name

    @field_validator("date")
    @classmethod
    def issue_date(cls, value: str) -> str:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError("Use YYYY-MM-DD")
        return value

    @field_validator("*")
    @classmethod
    def plain_text(cls, value: str) -> str:
        if not value.isprintable() or any(token in value for token in ("%<", "%%", "\\", "{", "}")):
            raise ValueError("Use single-line text without DXF formatting or field codes")
        return value


class Cell(Record):
    key: str
    handle: str
    entity: str
    layer: str
    text: str
    position: tuple[float, float, float]
    style: str
    problems: list[str]


class Table(Record):
    layout: str
    target: str
    kind: Kind
    block: str | None = None
    cells: list[Cell]
    suggested_rows: list[Row]
    problems: list[str]


class Inventory(Record):
    version: Literal[1] = 1
    source_sha256: Digest
    tables: list[Table]


class Template(Record):
    version: Literal[1] = 1
    kind: Kind
    identity: Digest
    rows: list[Row] = Field(min_length=1, max_length=100)


class Selection(Record):
    layout: Name
    target: Name
    rows: list[Row] = Field(min_length=1, max_length=100)
    template_identity: Digest | None = None
    entry: RevisionEntry


class Preview(Record):
    version: Literal[1] = 1
    source_sha256: Digest
    selection: Selection
    kind: Kind
    block: str | None
    template: Template | None
    current: list[list[Cell]]
    destination: int | None
    problems: list[str]


class RowApproval(Record):
    """Explicit approval of one exact preview file by a named operator."""

    preview_sha256: Digest
    reviewer: Name

    @field_validator("reviewer")
    @classmethod
    def single_line(cls, value: str) -> str:
        if not value.isprintable():
            raise ValueError("Use a single-line reviewer name")
        return value


class FieldChange(Record):
    tag: str
    handle: str
    before: str
    after: str


class IssueReceipt(Record):
    version: Literal[1] = 1
    approval: RowApproval
    source_sha256: Digest
    output_sha256: Digest
    template_identity: Digest
    layout: str
    target: str
    block: str | None
    row: int
    changes: list[FieldChange]
    dimensions_checked: int


class ReviewedSet(Record):
    sha256: Digest
    host: str
    drawings: dict[str, Digest]
    resolved: int
    excluded_overlays: int


class SetPreview(Preview):
    drawing_set: ReviewedSet


class SetReceipt(IssueReceipt):
    source_set_sha256: Digest
    issued_set_sha256: Digest
