"""Inventory sheet-local title blocks and resolve a proposed row without writing DXF."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from itertools import chain
from pathlib import Path

import ezdxf

from ..models.revision_table import (
    CURRENT_NATIVE_VERSION,
    FIELDS,
    Cell,
    Inventory,
    NativeVersion,
    Preview,
    ReviewedSet,
    Row,
    Selection,
    SetPreview,
    Table,
    Template,
)
from ..settings import settings
from .native_table import read_native_table
from .plan_converter import drawing_digest
from .review import MAX_SOURCE, ReviewError, check_files, operation, same_review
from .revision_frame import check_entry, revision_frames
from .revision_grid import cell_text, suggest_grid
from .revision_visibility import entity_plot_problem
from .xref_graph import XrefRequest, resolve_xrefs, standalone_gap

_TAG = re.compile(
    r"(REV(?:ISION)?|DATE|DESC(?:RIPTION)?|BY|INITIALS)[_-]?(\d{1,3})", re.I | re.ASCII
)
_COLUMN = {"REV": 0, "REVISION": 0, "DATE": 1, "DESC": 2, "DESCRIPTION": 2, "BY": 3, "INITIALS": 3}


def _suggest(cells: list[Cell]) -> list[Row]:
    groups: dict[int, dict[int, str]] = defaultdict(dict)
    for cell in cells:
        match = _TAG.fullmatch(cell.key)
        if not match:
            continue
        field, number = match.groups()
        column = _COLUMN[field.upper()]
        row = groups[int(number)]
        if column in row:
            return []
        row[column] = cell.key
    if len(groups) > 100 or any(len(row) != 4 for row in groups.values()):
        return []
    return [(row[0], row[1], row[2], row[3]) for _, row in sorted(groups.items())]


def _protection(doc, entity) -> list[str]:
    layer = entity.dxf.layer
    if layer not in doc.layers:
        return [f"Missing layer {layer}"]
    if doc.layers.get(layer).is_locked():
        return [f"Locked layer {layer}"]
    if layer.upper() in settings.protected_layers:
        return [f"Protected layer {layer}"]
    if problem := entity_plot_problem(entity):
        return [problem]
    return []


def _cell(doc, entity, owner) -> Cell:
    kind = entity.dxftype()
    handle = entity.dxf.handle
    issues = _protection(doc, entity)
    if entity.dxf.owner != owner:
        issues.append(f"Wrong owner for {handle}")
    text = cell_text(entity)
    if kind == "ATTRIB" and (
        entity.is_const or entity.is_invisible or entity.has_embedded_mtext_entity
    ):
        issues.append(f"Unsupported attribute {handle}")
    if "%<" in text or entity.has_extension_dict:
        issues.append(f"Field or extended data on {handle}")
    return Cell(
        key=entity.dxf.tag if kind == "ATTRIB" else handle,
        handle=handle,
        entity=kind,
        layer=entity.dxf.layer,
        text=text,
        position=tuple(entity.dxf.insert),
        style=entity.dxf.style,
        problems=issues,
    )


def _insert(doc, layout, ref) -> Table | None:
    block = doc.blocks.get(ref.dxf.name)
    issues = _protection(doc, ref)
    external = bool(block is not None and (block.block.is_xref or block.block.is_xref_overlay))
    if external:
        issues.append("Externally owned title block")
    elif block is None:
        issues.append("Missing block definition")
    elif not ref.attribs:
        return None
    elif block.name == "ISSUE_BOX":
        # An instance can have a different layer from its attribute definitions.
        for part in chain((block.block,), block.attdefs()):
            if problem := entity_plot_problem(part):
                issues.append(problem)
                break
    if ref.mcount > 1:
        issues.append("Block array has no unique destination")
    if ref.dxf.owner != layout.block_record_handle:
        issues.append("Wrong block owner")
    cells = [_cell(doc, a, ref.dxf.handle) for a in ref.attribs]
    return Table(
        layout=layout.name,
        target=ref.dxf.handle,
        kind="external" if external else "attributes",
        block=ref.dxf.name,
        cells=cells,
        suggested_rows=[] if issues else _suggest(cells),
        problems=issues,
    )


def _tables(doc, digest: str | None = None, *, version: NativeVersion = CURRENT_NATIVE_VERSION):
    for layout in doc.layouts:
        text = []
        for entity in layout:
            kind = entity.dxftype()
            if kind == "INSERT":
                table = _insert(doc, layout, entity)
                if table:
                    yield table
            elif kind in {"ACAD_TABLE", "TABLE"}:
                problems = ["Native TABLE entity is read-only"]
                native = None
                if digest and kind == "ACAD_TABLE":
                    try:
                        native = read_native_table(entity, layout.name, digest, version=version)
                    except ValueError:
                        problems.append("Could not safely decode the native cells.")
                yield Table(
                    native=native,
                    layout=layout.name,
                    target=entity.dxf.handle,
                    kind="native",
                    cells=[],
                    suggested_rows=[],
                    problems=problems,
                )
            elif kind in {"TEXT", "MTEXT"}:
                text.append(_cell(doc, entity, layout.block_record_handle))
        for frame, _ in revision_frames(layout):
            yield frame
        if text:
            yield Table(
                layout=layout.name,
                target="text",
                kind="text",
                cells=text,
                suggested_rows=suggest_grid(layout, text),
                problems=[],
            )


def _template(doc, table: Table, rows: list[Row], cells: list[list[Cell]]) -> Template:
    # Rebind tags on a new instance of the same block. Grid cells instead
    # retain their sheet, native handles, placement and type. Neither identity
    # includes past revision values, which are checked on every new preview.
    shape: tuple
    if table.kind == "attributes":
        block = doc.blocks.get(table.block)
        definitions = sorted(
            (e.dxf.tag, tuple(e.dxf.insert), e.dxf.style, e.dxf.layer, e.dxf.flags)
            for e in block
            if e.dxftype() == "ATTDEF"
        )
        shape = (table.block, definitions, sorted((c.key, c.style, c.layer) for c in table.cells))
    elif table.kind == "framed":
        shape = (
            table.layout,
            table.target,
            [(c.key, c.position, c.style, c.layer) for c in table.cells],
        )
    else:
        shape = (
            table.layout,
            [(c.handle, c.entity, c.position, c.style, c.layer) for row in cells for c in row],
        )
    canonical = json.dumps(
        [doc.units, table.kind, shape, rows],
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )
    return Template(
        kind=table.kind, rows=rows, identity=hashlib.sha256(canonical.encode()).hexdigest()
    )


def _resolve(doc, table: Table, selection: Selection, digest: str) -> Preview:
    problems = list(table.problems)
    index: dict[str, list[Cell]] = defaultdict(list)
    for c in table.cells:
        index[c.key.casefold()].append(c)
    seen = set()
    current = []
    for number, keys in enumerate(selection.rows, 1):
        row = []
        for field, key in zip(FIELDS, keys, strict=True):
            matches = index[key.casefold()]
            if len(matches) != 1:
                why = "Missing" if not matches else "Ambiguous"
                problems.append(f"{why} {field} field {key} in row {number}")
                continue
            cell = matches[0]
            identity = cell.key if table.kind == "framed" else cell.handle
            if identity in seen:
                problems.append(f"Repeated field {key} in row {number}")
            seen.add(identity)
            row.append(cell)
            problems.extend(cell.problems)
        current.append(row)
    # Omitting a partially populated numbered row can hide an earlier issue.
    if table.kind == "attributes":
        revision_tags = {
            c.key.casefold()
            for c in table.cells
            if re.fullmatch(r"REV(?:ISION)?[_-]?\d+", c.key, re.I | re.ASCII)
        }
        if revision_tags and revision_tags != {row[0].casefold() for row in selection.rows}:
            problems.append("Include all numbered revision fields")
    if table.kind == "framed":
        problems.extend(check_entry(selection.entry))
        if table.suggested_rows != selection.rows:
            problems.append("Use all frame positions from top to bottom in header order.")
    elif table.kind == "text" and table.suggested_rows:
        mapped = [tuple(k.upper() for k in row) for row in selection.rows]
        # A separate loose-text template can share a sheet with the ruled grid.
        grid_handles = {h for row in table.suggested_rows for h in row}
        if seen.intersection(grid_handles) and mapped != table.suggested_rows:
            which = "both rows" if len(table.suggested_rows) == 2 else "every grid row"
            problems.append(f"Map {which} from top to bottom in column order")
    elif table.suggested_rows:
        expected = {tuple(k.casefold() for k in row) for row in table.suggested_rows}
        supplied = {tuple(k.casefold() for k in row) for row in selection.rows}
        if expected != supplied:
            problems.append(
                "Map every numbered row in revision, date, description and initials order"
            )
    template = None
    destination = None
    if not problems:
        template = _template(doc, table, selection.rows, current)
        if selection.template_identity and selection.template_identity != template.identity:
            problems.append("Template identity changed. Review the selected fields again")
            template = None
        revisions = set()
        for number, row in enumerate(current, 1):
            values = [c.text.strip() for c in row]
            if not any(values):
                if destination is None:
                    destination = number
                continue
            if not all(values):
                problems.append(f"Row {number} is partially occupied")
            if destination is not None:
                problems.append(f"Occupied row {number} follows blank row {destination}")
            code = values[0].casefold()
            if code and (code in revisions or code == selection.entry.revision.casefold()):
                problems.append(f"Duplicate revision {values[0]} in row {number}")
            revisions.add(code)
        if destination is None:
            problems.append("Revision table is full")
    return Preview(
        source_sha256=digest,
        selection=selection,
        kind=table.kind,
        block=table.block,
        current=current,
        template=template,
        destination=None if problems else destination,
        problems=list(dict.fromkeys(problems)),
    )


@operation
def review_table(
    source: Path,
    selection: Selection | None = None,
    expected: str | None = None,
    *,
    drawing_set: Path | None = None,
    native_version: NativeVersion = CURRENT_NATIVE_VERSION,
) -> Inventory | Preview:
    check_files(source, limit=MAX_SOURCE)
    digest = drawing_digest(source)
    if expected and digest != expected:
        raise ReviewError("changed", "The drawing changed. Reopen the revision table.")
    doc = ezdxf.readfile(source)
    if drawing_digest(source) != digest:
        raise ReviewError("changed", "Drawing changed during review.")
    if selection is None:
        return Inventory(
            source_sha256=digest, tables=list(_tables(doc, digest, version=native_version))
        )
    for table in _tables(doc):
        if table.layout == selection.layout and table.target == selection.target:
            preview = _resolve(doc, table, selection, digest)
            if drawing_set is not None:
                return _bind_set(preview, drawing_set)
            if gap := standalone_gap(doc, digest):
                return preview.model_copy(
                    update={
                        "destination": None,
                        "problems": [
                            *preview.problems,
                            f"Incomplete drawing set. {gap.host_layout} [{gap.source.handle}] "
                            f"{gap.block} ({gap.status}). Open a verified set before issuing.",
                        ],
                    }
                )
            return preview
    raise ReviewError("sheet", "Choose an existing table on the selected layout.")


def _bind_set(preview: Preview, archive: Path) -> SetPreview:
    # A packaged set has a canonical manifest. No host override or ambient search paths.
    from .xref_files import MAX_TOTAL

    check_files(archive, limit=MAX_TOTAL)
    digest = drawing_digest(archive)
    report = resolve_xrefs(XrefRequest(archive=archive, host=""))
    drawings = {item.path: item.sha256 for item in report.drawings}
    if drawings.get(report.host) != preview.source_sha256 or drawing_digest(archive) != digest:
        raise ReviewError("changed", "The reviewed set must contain the exact working host DXF.")
    binding = ReviewedSet(
        sha256=digest,
        host=report.host,
        drawings=drawings,
        resolved=report.resolved,
        excluded_overlays=report.excluded_overlays,
    )
    return SetPreview(**preview.model_dump(), drawing_set=binding)


def replay_table(source: Path, saved: dict, *, drawing_set: Path | None = None) -> Preview:
    prior = (
        SetPreview if isinstance(saved, dict) and "drawing_set" in saved else Preview
    ).model_validate(saved)
    if isinstance(prior, SetPreview) and drawing_set is None:
        raise ReviewError("drawing_set", "Supply the reviewed --drawing-set ZIP for this preview.")
    actual = review_table(source, prior.selection, prior.source_sha256, drawing_set=drawing_set)
    if not isinstance(actual, Preview) or not same_review(saved, actual.model_dump(mode="json")):
        raise ReviewError(
            "changed", "Saved revision preview differs from the drawing or selection."
        )
    return actual
