"""Plan a single ACAD_TABLE row and check a separate drawing returned by CAD."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from math import isclose
from pathlib import Path

import ezdxf
from ezdxf.entities import MText
from ezdxf.entities.acad_table import AcadTableBlockContent
from ezdxf.lldxf.tags import group_tags

from ..models.config_schema import RuleConfig
from ..models.revision_table import (
    FIELDS,
    NativeRowCheck,
    NativeRowPlan,
    NativeTableWithGraphics,
    RevisionEntry,
)
from ..settings import settings
from .native_table import read_native_table
from .pdf_measure import parse_evidence_json, read_evidence_json
from .plan_converter import drawing_digest
from .review import MAX_SOURCE, ReviewError, check_files, operation, same_review
from .table_graphics import EXTENSION_WARNING, NativeTableGrid, single_tag
from .xref_graph import standalone_gap

_ROLES = {
    "REV": "revision",
    "REVISION": "revision",
    "DATE": "date",
    "DESCRIPTION": "description",
    "DESC": "description",
    "BY": "initials",
    "INITIALS": "initials",
}


class NativeRowError(ReviewError):
    """A row decision safe to show in the workstation, without parser diagnostics."""

    def __init__(self, detail: str):
        super().__init__("native_row", detail)


@dataclass(frozen=True)
class _Label:
    text: str
    x: float
    y: float
    row_fraction: float
    formatting: tuple

    def matches_template(self, other: _Label) -> bool:
        # Use block-local coordinates even on rotated sheets. Only the row
        # fraction involves arithmetic, so allow roundoff there alone.
        return (
            self.x == other.x
            and isclose(self.row_fraction, other.row_fraction, rel_tol=0, abs_tol=1e-9)
            and self.formatting == other.formatting
        )


@dataclass(frozen=True)
class _Schedule:
    table: NativeTableWithGraphics
    placement: tuple
    style: tuple
    lines: Counter
    labels: dict[tuple[int, int], _Label]


def _check_graphics(table: NativeTableWithGraphics, protected: set[str]) -> None:
    g = table.graphics
    if g.plot_issue:
        raise ValueError(g.plot_issue)
    if g.locked is not False or g.layer.upper() in protected:
        raise NativeRowError(f"Locked, unknown or protected table layer {g.layer}.")
    if g.rotation_degrees is None:
        raise NativeRowError("Check the native table placement and rotation in CAD.")
    for warning in g.warnings:
        if warning != EXTENSION_WARNING:
            raise ValueError(warning)
    readable = sum(cell.kind != "merged" for row in table.rows for cell in row)
    for name, present, check in (
        ("block", True, g.block),
        ("proxy", table.proxy_graphics, g.proxy),
        ("linked", table.extension_data, g.linked),
    ):
        if not present:
            continue
        if check and check.mismatches:
            mismatch = check.mismatches[0]
            raise NativeRowError(f"Check {name} text at R{mismatch.row}C{mismatch.column}.")
        if not check or check.warnings or check.checked != readable:
            raise NativeRowError(f"Cannot check every {name} cell. Inspect this table in CAD.")


def _check_cells(tags, table: NativeTableWithGraphics) -> None:
    """Accept literal values and empty slots only, including beneath a merged title."""
    title = table.rows[0][1].kind == "merged"
    for i, group in enumerate(group_tags(tags, splitcode=171)):
        r, c = divmod(i, 4)
        cell = table.rows[r][c]
        merged = title and r == 0 and c > 0
        width = 4 if title and i == 0 else 1
        display_flags = single_tag(group[:10], 91)
        prefix = [
            (171, 1),
            (172, 0),
            (173, int(merged)),
            (174, 0),
            (175, width),
            (176, 1),
            (91, display_flags),
            (178, 0),
            (145, 0.0),
            (92, 0),
            (301, "CELL_VALUE"),
        ]
        # The two observed plain-text encodings differ in their display flags.
        # Never accept a merged continuation carrying hidden values or field links.
        if (
            cell.kind == "text"
            and not merged
            and cell.value.strip() == cell.value
            and cell.value.isprintable()
            and not any(code in cell.value for code in ("^", "%%", "\\", "{", "}"))
        ):
            flags = single_tag(group, 93)
            payload = [(93, flags), (90, 4), (1, cell.value)]
            valid = (display_flags, flags) in ((0, 2), (262144, 0))
        else:
            payload = [(93, 3), (90, 0), (91, 0)]
            valid = cell.kind == ("merged" if merged else "blank") and display_flags == 0
        suffix = [(94, 0), (300, ""), (302, cell.value), (304, "ACVALUE_END")]
        if not valid or list(group) != prefix + payload + suffix:
            raise NativeRowError(f"Check native value, span or override at R{r + 1}C{c + 1}.")


def _style(doc, header) -> tuple:
    """ODA may allocate fresh style handles while retaining the same named definition."""
    handle = single_tag(header, 342)
    if handle is None:
        return ()
    styles = doc.rootdict.get("ACAD_TABLESTYLE")
    style = doc.entitydb.get(handle)
    if (
        styles is None
        or styles.dxftype() != "DICTIONARY"
        or style is None
        or style.dxftype() != "TABLESTYLE"
        or style.dxf.owner != styles.dxf.handle
    ):
        raise NativeRowError("Unresolved native table style.")
    tags = style.xtags.get_subclass("AcDbTableStyle")
    name = single_tag(tags, 3)
    if not name or styles.get(name) is not style or len(tags) > 4096:
        raise NativeRowError("Ambiguous native table style.")
    if not style.has_extension_dict:
        return (tuple(tags),)
    links = style.get_extension_dict().dictionary
    key = "ACAD_ROUNDTRIP_2008_TABLESTYLE_CELLSTYLEMAP"
    mapping = links.get(key)
    if (
        links.dxf.owner != handle
        or len(links) != 1
        or mapping is None
        or mapping.dxftype() != "CELLSTYLEMAP"
        or mapping.dxf.owner != links.dxf.handle
        or mapping.has_extension_dict
        or doc.entitydb.get(mapping.dxf.handle) is not mapping
    ):
        raise NativeRowError("Unresolved native cell style map.")
    cells = mapping.xtags.get_subclass("AcDbCellStyleMap")
    if len(cells) > 65536:
        raise NativeRowError("Oversize native cell style map.")
    return tuple(tags), tuple(cells)


def _exclusive_block(doc, entity, table):
    block = doc.blocks.get(table.graphics_block)
    if block is None:
        raise NativeRowError("Missing native graphics block.")
    for other in doc.entitydb.values():
        if other is entity:
            continue
        if other.dxftype() == "INSERT":
            name = other.dxf.name
        elif isinstance(other, AcadTableBlockContent):
            name = other.dxf.get("geometry", "")
        else:
            continue
        if name.upper() == block.name.upper():
            raise NativeRowError("The native table shares its graphics block.")
    return block


def _read(path: Path, layout: str, target: str, rules: RuleConfig | None) -> _Schedule:
    check_files(path, limit=MAX_SOURCE)
    digest = drawing_digest(path)
    doc = ezdxf.readfile(path)
    if drawing_digest(path) != digest:
        raise ReviewError("changed", "Drawing changed while checking the native row.")
    matches = [
        e
        for sheet in doc.layouts
        if sheet.name == layout
        for e in sheet
        if isinstance(e, AcadTableBlockContent) and e.dxf.handle == target.upper()
    ]
    if len(matches) != 1:
        raise NativeRowError("Choose one native table on the exact layout and handle.")
    entity = matches[0]
    table = read_native_table(entity, layout, digest, version=6)
    if table.shape[1] != 4:
        raise NativeRowError("Choose a four-column native revision table.")
    protected = {
        name.upper() for name in (*settings.protected_layers, *RuleConfig().protected_layers)
    }
    if rules:
        protected.update(name.upper() for name in rules.protected_layers)
        if table.graphics_block.upper() in {name.upper() for name in rules.protected_blocks}:
            raise NativeRowError("The native table graphics block is protected.")
    _check_graphics(table, protected)
    if standalone_gap(doc, digest):
        raise NativeRowError(
            "Review referenced drawing sets separately before checking native rows."
        )
    if entity.has_extension_dict and set(entity.get_extension_dict().dictionary.keys()) != {
        "ACAD_XREC_ROUNDTRIP"
    }:
        raise NativeRowError("Additional native table extension data needs CAD review.")
    block = _exclusive_block(doc, entity, table)
    tags = entity.xtags.get_subclass("AcDbTable")
    header = tags[: tags.tag_index(171)]
    if any(single_tag(header, code, 0) for code in (93, 94, 95, 96)):
        raise NativeRowError("Inspect native table overrides in CAD.")
    _check_cells(tags, table)
    placement = (
        doc.units,
        table.graphics.layer,
        tuple(entity.xtags.get_subclass("AcDbBlockReference")),
        tuple(tag for tag in header if tag.code != 342),
    )
    lines: Counter = Counter()
    labels: dict[tuple[int, int], _Label] = {}
    grid = NativeTableGrid(header, tags, table)
    for part in block:
        dxf = part.dxf
        if doc.layers.get(dxf.layer).is_locked() or dxf.layer.upper() in protected:
            raise NativeRowError(f"Locked or protected table graphics on {dxf.layer}.")
        if part.dxftype() == "LINE":
            lines[dxf.layer, tuple(dxf.start), tuple(dxf.end)] += 1
        elif isinstance(part, MText):
            address = grid.address(dxf.insert)
            if address is None:
                raise NativeRowError("Cannot identify a unique native label in its cell.")
            row, col = address
            top, bottom = grid.y[row], grid.y[row + 1]
            labels[row + 1, col + 1] = _Label(
                part.text,
                dxf.insert.x,
                dxf.insert.y,
                (-dxf.insert.y - top) / (bottom - top),
                (
                    dxf.layer,
                    dxf.style,
                    dxf.char_height,
                    dxf.width,
                    dxf.attachment_point,
                    dxf.flow_direction,
                    dxf.color,
                    dxf.true_color,
                    dxf.transparency,
                ),
            )
    return _Schedule(table, placement, _style(doc, header), lines, labels)


def _plan(table: NativeTableWithGraphics, entry: RevisionEntry) -> NativeRowPlan:
    if any("^" in value for value in entry.model_dump().values()):
        raise NativeRowError("Use plain text without caret codes in a native revision row.")
    header = int(table.rows[0][1].kind == "merged")
    if header >= len(table.rows) or (header and not table.rows[0][0].value):
        raise NativeRowError("Missing native revision title or headers.")
    columns = [_ROLES.get(c.value.upper(), "") for c in table.rows[header]]
    if set(columns) != set(FIELDS):
        raise NativeRowError("Expected unique REV, DATE, DESCRIPTION and BY headers.")
    destination = None
    seen = {entry.revision.casefold()}
    for number, row in enumerate(table.rows[header + 1 :], header + 2):
        if all(cell.kind == "blank" for cell in row):
            if destination is None:
                destination = number
            continue
        if not all(cell.kind == "text" for cell in row):
            raise NativeRowError(f"Native revision row {number} is partially occupied.")
        if destination is not None:
            raise NativeRowError(f"Occupied row {number} follows blank row {destination}.")
        code = row[columns.index("revision")].value.casefold()
        if code in seen:
            raise NativeRowError(f"Duplicate revision in native row {number}.")
        seen.add(code)
    if destination is None:
        raise NativeRowError("Native revision table is full.")
    return NativeRowPlan(
        original=table,
        header_row=header + 1,
        destination=destination,
        columns=(columns[0], columns[1], columns[2], columns[3]),
        entry=entry,
    )


@operation
def plan_native_row(
    source: Path, layout: str, target: str, entry: RevisionEntry, *, rules: RuleConfig | None = None
) -> NativeRowPlan:
    return _plan(_read(source, layout, target, rules).table, entry)


def _replay(source: Path, data: dict, rules: RuleConfig | None) -> tuple[_Schedule, NativeRowPlan]:
    saved = NativeRowPlan.model_validate(data)
    schedule = _read(source, saved.original.layout, saved.original.target, rules)
    actual = _plan(schedule.table, saved.entry)
    if not same_review(data, actual.model_dump(mode="json")):
        raise NativeRowError("Native row plan differs from the original drawing. Review it again.")
    return schedule, actual


@operation
def replay_native_plan(
    source: Path, data: dict, *, rules: RuleConfig | None = None
) -> NativeRowPlan:
    return _replay(source, data, rules)[1]


@operation
def check_native_row(
    original: Path,
    returned: Path,
    saved: bytes,
    approved: str,
    *,
    verify: Path | None = None,
    rules: RuleConfig | None = None,
) -> NativeRowCheck:
    check_files(verify)
    digest = sha256(saved).hexdigest()
    if digest != approved:
        raise NativeRowError("Approval does not match the reviewed native row plan.")
    before, plan = _replay(original, parse_evidence_json(saved, "native row plan"), rules)
    after = _read(returned, plan.original.layout, plan.original.target, rules)
    left, right = before.table, after.table
    if (
        left.shape != right.shape
        or before.placement != after.placement
        or before.lines != after.lines
    ):
        raise NativeRowError("Native table grid, placement or layer changed.")
    if before.style != after.style:
        raise NativeRowError("Native table style or cell style map changed.")
    if (left.proxy_graphics and not right.proxy_graphics) or (
        left.extension_data and not right.extension_data
    ):
        raise NativeRowError("The returned table lost proxy or linked data.")
    for r, cells in enumerate(right.rows, 1):
        for c, cell in enumerate(cells, 1):
            if r == plan.destination:
                field = plan.columns[c - 1]
                if cell.kind != "text" or cell.value != getattr(plan.entry, field):
                    raise NativeRowError(f"Expected the reviewed {field} at R{r}C{c}.")
            elif cell != left.rows[r - 1][c - 1]:
                raise NativeRowError(f"Unexpected change outside the reviewed row at R{r}C{c}.")
    if any(after.labels.get(cell) != label for cell, label in before.labels.items()):
        raise NativeRowError("An existing native table label moved or changed formatting.")
    # Each text cell has exactly one block label, verified by _check_graphics.
    # For the first issue only the header is available as a layout reference.
    row = plan.destination
    for col in range(1, 5):
        if not after.labels[row, col].matches_template(before.labels[row - 1, col]):
            raise NativeRowError(
                f"Check label placement and formatting at R{row}C{col} against R{row - 1}C{col}."
            )
    if (
        drawing_digest(original) != left.source_sha256
        or drawing_digest(returned) != right.source_sha256
    ):
        raise ReviewError("changed", "A drawing changed while checking the returned table.")
    report = NativeRowCheck(plan_sha256=digest, plan=plan, returned=right)
    if verify and not same_review(read_evidence_json(verify), report.model_dump(mode="json")):
        raise NativeRowError("The saved row check differs from this drawing pair or plan.")
    return report
