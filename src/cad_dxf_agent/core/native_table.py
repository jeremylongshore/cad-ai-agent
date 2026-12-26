"""Read embedded ACAD_TABLE values without expanding references or proxy graphics."""

from __future__ import annotations

from ezdxf.lldxf.const import DXFKeyError
from ezdxf.lldxf.tags import Tags, group_tags

from ..models.revision_table import (
    MAX_NATIVE_CELLS,
    MAX_NATIVE_TEXT,
    Inventory,
    NativeAction,
    NativeCell,
    NativeChange,
    NativeComparison,
    NativeComparisonV1,
    NativeComparisonV2,
    NativeTable,
    NativeTableV1,
    NativeTableV2,
)
from .table_graphics import check_graphics, single_tag


def _cell(tags: Tags) -> NativeCell:
    # The order matters. A field or block can also carry an empty cached value.
    if single_tag(tags, 173, 0):
        return NativeCell(kind="merged")
    if single_tag(tags, 171) == 2:
        return NativeCell(kind="block", value=single_tag(tags, 340, ""))
    if single_tag(tags, 171) != 1:
        return NativeCell(kind="unknown")
    if field := single_tag(tags, 344):
        return NativeCell(kind="field", value=field)
    if single_tag(tags, 301) is not None:
        if single_tag(tags, 301) != "CELL_VALUE" or single_tag(tags, 304) != "ACVALUE_END":
            return NativeCell(kind="unknown")
        data = tags[tags.tag_index(301) + 1 : tags.tag_index(304)]
        display = single_tag(data, 302)
        storage = single_tag(data, 90)
        raw = single_tag(data, 1)
        if (
            display is None
            or single_tag(tags, 302) != display
            or single_tag(tags, 1) != raw
            or tags.has_tag(2)
            or tags.has_tag(3)
        ):
            return NativeCell(kind="unknown")
        if storage == 0 and not display and raw is None:
            return NativeCell(kind="blank")
        if storage != 4:
            return NativeCell(kind="display", value=display)
        if raw != display:
            return NativeCell(kind="conflict", value=display)
        text = display
    else:
        # R2004 uses a final group 1 preceded by optional 2 or 3 chunks.
        chunks = [(code, value) for code, value in tags if code in (1, 2, 3)]
        if not chunks or chunks[-1][0] != 1 or single_tag(tags, 1) is None or tags.has_tag(302):
            return NativeCell(kind="unknown")
        text = "".join(v for _, v in chunks)
    if "%<" in text:
        return NativeCell(kind="field")
    return NativeCell(kind="text" if text else "blank", value=text)


def read_native_table(entity, layout: str, digest: str) -> NativeTableV2:
    """Bound work before reshaping records. Groups 91 and 92 repeat in cells."""
    try:
        if (
            entity.doc is None
            or entity.doc.entitydb.get(entity.dxf.handle) is not entity
            or entity.dxf.owner != entity.doc.layouts.get(layout).block_record_handle
        ):
            raise ValueError("Ambiguous native table owner or handle.")
        tags = entity.xtags.get_subclass("AcDbTable")
        reference = entity.xtags.get_subclass("AcDbBlockReference")
        header = tags[: tags.tag_index(171)]
    except (DXFKeyError, ValueError, AttributeError) as exc:
        raise ValueError("Missing native table header or cells.") from exc
    rows, cols = single_tag(header, 91, 0), single_tag(header, 92, 0)
    if rows <= 0 or cols <= 0 or rows * cols > MAX_NATIVE_CELLS:
        raise ValueError(f"Expected 1–{MAX_NATIVE_CELLS} native table cells.")
    cells: list[NativeCell] = []
    size = 0
    for group in group_tags(tags, splitcode=171):
        if len(cells) >= rows * cols:
            raise ValueError("Extra native cells beyond the declared table size.")
        cell = _cell(Tags(group))
        size += len(cell.value)
        if size > MAX_NATIVE_TEXT:
            raise ValueError("Native table text exceeds the inspection limit.")
        cells.append(cell)
    if len(cells) != rows * cols:
        raise ValueError("Missing native cells. Check the declared table size.")
    table = NativeTable(
        source_sha256=digest,
        layout=layout,
        target=entity.dxf.handle,
        graphics_block=single_tag(reference, 2, ""),
        proxy_graphics=bool(entity.proxy_graphic),
        extension_data=entity.has_extension_dict,
        rows=[cells[i : i + cols] for i in range(0, len(cells), cols)],
    )

    graphics = check_graphics(entity, table, header, tags, reference)
    return NativeTableV2(**table.model_dump(), graphics=graphics)


def select_native(inventory: Inventory, layout: str, target: str) -> NativeTableV2:
    tables = [
        t
        for t in inventory.tables
        if t.kind == "native" and t.layout == layout and t.target == target.upper()
    ]
    if len(tables) != 1 or tables[0].native is None:
        raise ValueError("Choose one readable native table on the specified layout and handle.")
    return tables[0].native


def compare_native(before: NativeTable, after: NativeTable) -> NativeComparison:
    """Compare by cell address only. Never align tables by nearby text."""
    if before.layout != after.layout or before.target != after.target:
        raise ValueError("Native table layout or handle changed. Select the same table.")
    if before.shape != after.shape:
        raise ValueError("Native table size changed. Review row and column alignment manually.")
    changes = []
    action: NativeAction
    for i, (old_row, new_row) in enumerate(zip(before.rows, after.rows, strict=True), 1):
        for j, (old, new) in enumerate(zip(old_row, new_row, strict=True), 1):
            if not old.is_plain or not new.is_plain:
                action = "review"
            elif old == new:
                continue
            elif old.kind == "blank":
                action = "filled"
            elif new.kind == "blank":
                action = "cleared"
            else:
                action = "changed"
            changes.append(NativeChange(row=i, column=j, action=action, before=old, after=new))
    result = NativeComparison(
        layout=after.layout,
        target=after.target,
        original_sha256=before.source_sha256,
        source_sha256=after.source_sha256,
        shape=after.shape,
        changes=changes,
    )
    if isinstance(before, NativeTableV2) and isinstance(after, NativeTableV2):
        return NativeComparisonV2(
            **result.model_dump(), original_graphics=before.graphics, graphics=after.graphics
        )
    return NativeComparisonV1(**result.model_dump())


def legacy_native(report: NativeTable | NativeComparison) -> NativeTableV1 | NativeComparisonV1:
    """Reproduce only the fields covered by a version 1 report."""
    if isinstance(report, NativeTable):
        return NativeTableV1(**report.model_dump(exclude={"graphics", "version"}))
    return NativeComparisonV1(
        **report.model_dump(exclude={"graphics", "original_graphics", "version"})
    )
