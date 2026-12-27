"""Read-only revision table inventory, template and source-bound proposal."""

from datetime import date
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_serializer,
    model_validator,
)

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Kind = Literal["attributes", "text", "native", "external", "framed"]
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


MAX_NATIVE_CELLS = 4096
MAX_NATIVE_TEXT = 512 * 1024


class NativeValue(Record):
    """Value payload from CELL_VALUE. Keep numeric text safe across JSON clients."""

    storage: int | None
    flags: int | None
    empty: bool | None
    units: int | None
    format_code: str | None = Field(max_length=65536)
    raw_group: int | None
    raw: str | None = Field(max_length=65536)

    @model_validator(mode="after")
    def consistent(self):
        if self.empty != (None if self.flags is None else bool(self.flags & 1)):
            raise ValueError("The native empty flag differs from the cell flags.")
        if (self.raw_group is None) != (self.raw is None):
            raise ValueError("A stored value requires its DXF group.")
        return self


NativeCellKind = Literal[
    "text",
    "blank",
    "field",
    "merged",
    "block",
    "conflict",
    "display",
    "unknown",
    "formatted",
    "unsupported",
    "empty",
]


class NativeCell(Record):
    kind: NativeCellKind
    value: str = Field(default="", max_length=65536)
    record: NativeValue | None = None

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        data = handler(self)
        # Older reports and legacy cells have no typed record.
        if self.record is None:
            data.pop("record", None)
        return data

    @property
    def stored_size(self) -> int:
        if not self.record:
            return 0
        return len(self.record.raw or "") + len(self.record.format_code or "")

    @model_validator(mode="after")
    def consistent(self):
        if self.is_plain and bool(self.value) != (self.kind == "text"):
            raise ValueError("Invalid native text or blank.")
        return self

    @property
    def is_plain(self) -> bool:
        return self.kind in ("text", "blank")

    @property
    def label(self) -> str:
        if self.kind == "text":
            return self.value
        label = f"[{self.kind}]" + (f" {self.value}" if self.value else "")
        if self.record and not self.is_plain:
            raw = self.record.raw
            label += f" · stored {raw!r}" if raw is not None else " · no stored payload"
            if self.record.format_code:
                label += f" · format {self.record.format_code!r}"
            if self.record.empty:
                label += " · empty flag"
        return label


class TextMismatch(Record):
    row: int = Field(ge=1, le=MAX_NATIVE_CELLS)
    column: int = Field(ge=1, le=MAX_NATIVE_CELLS)
    expected: str = Field(max_length=65536)
    found: list[str] = Field(max_length=MAX_NATIVE_CELLS)
    sources: list[str] = Field(max_length=MAX_NATIVE_CELLS)

    @model_validator(mode="after")
    def paired(self):
        if len(self.found) != len(self.sources):
            raise ValueError("Each observed label requires a source.")
        return self

    @property
    def label(self) -> str:
        observed = ", ".join(
            f"{value!r} ({source})" for value, source in zip(self.found, self.sources, strict=True)
        )
        location = f"R{self.row}C{self.column}"
        return f"{location} · expected {self.expected!r} · found {observed or 'no text'}"


class TextCheck(Record):
    checked: int = Field(ge=0, le=MAX_NATIVE_CELLS)
    mismatches: list[TextMismatch] = Field(max_length=MAX_NATIVE_CELLS)
    warnings: list[str] = Field(max_length=32)


class LinkedTextCheck(TextCheck):
    handle: Name | None


class NativeGraphics(Record):
    layer: str
    locked: bool | None
    warnings: list[str] = Field(max_length=32)
    block: TextCheck
    proxy: TextCheck | None
    linked: LinkedTextCheck | None = None
    plot_issue: str | None = None
    rotation_degrees: float | None = Field(default=None, ge=0, lt=360)

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        data = handler(self)
        if self.linked is None:
            data.pop("linked", None)
        if self.plot_issue is None:
            data.pop("plot_issue", None)
        if self.rotation_degrees is None:
            data.pop("rotation_degrees", None)
        return data

    def lines(self):
        yield f"Layer {self.layer or '(unknown)'}" + (" · locked" if self.locked else "")
        if self.rotation_degrees is not None:
            yield f"Table rotation {self.rotation_degrees:.12g}°"
        if self.plot_issue:
            yield f"Check plot visibility · {self.plot_issue}"
        yield from self.warnings
        linked = "Linked content"
        if self.linked and self.linked.handle:
            linked += f" {self.linked.handle}"
        for label, check in (("Block", self.block), ("Proxy", self.proxy), (linked, self.linked)):
            if check is None:
                continue
            if check.checked:
                count = len(check.mismatches)
                cells = "cell" if check.checked == 1 else "cells"
                noun = "difference" if count == 1 else "differences"
                yield f"{label} · {check.checked} {cells} checked · {count} {noun}"
            else:
                yield f"{label} · text unchecked"
            yield from check.warnings
            for diff in check.mismatches:
                yield diff.label


class NativeTable(Record):
    kind: Literal["native-table"] = "native-table"
    source_sha256: Digest
    layout: Name
    target: Name
    graphics_block: str
    proxy_graphics: bool
    extension_data: bool
    rows: list[list[NativeCell]] = Field(min_length=1, max_length=MAX_NATIVE_CELLS)

    @model_validator(mode="after")
    def rectangular(self):
        height, width = self.shape
        if (
            not width
            or width * height > MAX_NATIVE_CELLS
            or any(len(r) != width for r in self.rows)
            or sum(len(c.value) for row in self.rows for c in row) > MAX_NATIVE_TEXT
            or sum(c.stored_size for row in self.rows for c in row) > MAX_NATIVE_TEXT
        ):
            raise ValueError("Invalid native table size.")
        if getattr(self, "version", 3) < 3 and any(
            c.record or c.kind in {"formatted", "unsupported", "empty"}
            for row in self.rows
            for c in row
        ):
            raise ValueError("Typed values require version 3.")
        return self

    @property
    def shape(self) -> tuple[int, int]:
        return len(self.rows), len(self.rows[0])


class NativeTableV1(NativeTable):
    version: Literal[1] = 1


NativeVersion = Literal[2, 3, 4, 5, 6]
CURRENT_NATIVE_VERSION: NativeVersion = 6


def native_version(value: object) -> NativeVersion:
    """V1 projects embedded cells from the same decoder as V2."""
    if type(value) is int:
        if value in (1, 2):
            return 2
        if value == 3:
            return 3
        if value == 4:
            return 4
        if value == 5:
            return 5
        if value == 6:
            return 6
    raise ValueError("Unknown native table report version.")


class NativeTableWithGraphics(NativeTable):
    version: NativeVersion
    graphics: NativeGraphics

    @model_validator(mode="after")
    def graphics_version(self):
        if self.version < 6 and self.graphics.plot_issue is not None:
            raise ValueError("Layer plot checks require version 6.")
        if self.version < 5 and self.graphics.rotation_degrees is not None:
            raise ValueError("Table rotation requires version 5.")
        if self.version < 4 and self.graphics.linked is not None:
            raise ValueError("Linked content requires version 4.")
        return self


NativeAction = Literal["filled", "cleared", "changed", "review"]


class NativeChange(Record):
    row: int
    column: int
    action: NativeAction
    before: NativeCell
    after: NativeCell


class NativeComparison(Record):
    kind: Literal["native-table-comparison"] = "native-table-comparison"
    layout: Name
    target: Name
    original_sha256: Digest
    source_sha256: Digest
    shape: tuple[int, int]
    changes: list[NativeChange]


class NativeComparisonV1(NativeComparison):
    version: Literal[1] = 1


class NativeComparisonWithGraphics(NativeComparison):
    version: NativeVersion
    original_graphics: NativeGraphics
    graphics: NativeGraphics


class Table(Record):
    native: NativeTableWithGraphics | None = None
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


class NativeRowPlan(Record):
    """Review instructions for a CAD operator, never an issue-revision input."""

    kind: Literal["native-row-plan"] = "native-row-plan"
    version: Literal[1] = 1
    original: NativeTableWithGraphics
    header_row: int = Field(ge=1, le=2)
    destination: int = Field(ge=2, le=MAX_NATIVE_CELLS)
    columns: Row
    entry: RevisionEntry


class NativeRowCheck(Record):
    """Evidence about one returned schedule, not the rest of the drawing."""

    kind: Literal["native-row-check"] = "native-row-check"
    version: Literal[1] = 1
    plan_sha256: Digest
    plan: NativeRowPlan
    returned: NativeTableWithGraphics
