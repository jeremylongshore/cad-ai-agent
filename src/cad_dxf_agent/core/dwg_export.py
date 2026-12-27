"""Keep the editable table and the text on the sheet together during DWG export."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import ezdxf
from ezdxf.addons import odafc

from ..models.revision_table import NativeCell, NativeTableWithGraphics
from .native_table import read_native_table
from .plan_converter import drawing_digest
from .table_graphics import HIDDEN_TABLE, single_tag


class TableExportError(ValueError):
    """A native table did not survive export or its copies already disagree."""


@dataclass(frozen=True)
class _Table:
    report: NativeTableWithGraphics
    placement: tuple
    spans: tuple
    linked_positions: frozenset[tuple[int, int]]


def _check_copies(table: NativeTableWithGraphics) -> None:
    graphics = table.graphics
    if graphics.rotation_degrees is None:
        raise TableExportError("Could not verify the native table placement or rotation.")
    if graphics.rotation_degrees and graphics.proxy is not None and not graphics.proxy.checked:
        raise TableExportError("Could not verify the rotated native table graphics.")
    if graphics.locked is None or any(c.kind == "conflict" for row in table.rows for c in row):
        raise TableExportError("The native table layer or stored cell values need review.")
    for check in (graphics.block, graphics.proxy, graphics.linked):
        if check is None:
            continue
        if check.mismatches:
            cell = check.mismatches[0]
            raise TableExportError(
                f"Native table text disagrees with its stored value at R{cell.row}C{cell.column}."
            )
    readable = sum(c.is_plain or c.kind == "formatted" for row in table.rows for c in row)
    if graphics.block.checked != readable:
        raise TableExportError("Could not verify the readable labels in the native table block.")


def _tables(doc, path: Path) -> dict[tuple[str, str], _Table]:
    tables = {}
    digest = None
    for layout in doc.layouts:
        for entity in layout:
            if entity.dxftype() != "ACAD_TABLE":
                continue
            if digest is None:
                digest = drawing_digest(path)
            positions: set[tuple[int, int]] = set()
            table = read_native_table(entity, layout.name, digest, linked_positions=positions)
            _check_copies(table)
            key = (layout.name, table.target)
            if key in tables:
                raise TableExportError("Duplicate native table identity.")
            tags = entity.xtags.get_subclass("AcDbTable")
            header = tags[: tags.tag_index(171)]
            # Compare the same native tags used for graphics verification.
            # The entity namespace can retain a different, cached direction.
            reference = entity.xtags.get_subclass("AcDbBlockReference")
            placement = (
                doc.units,
                tuple(single_tag(reference, 10)),
                tuple(single_tag(header, 11)),
                tuple((k, v) for k, v in header if k in (141, 142)),
            )
            spans = tuple((k, v) for k, v in tags if k in (173, 175, 176))
            tables[key] = _Table(table, placement, spans, frozenset(positions))
    return tables


def _same_value(old: NativeCell, new: NativeCell) -> bool:
    if old == new:
        return True
    if old.kind != new.kind or old.value != new.value or not old.record or not new.record:
        return False
    # ODA resets these flags while retaining the literal or uppercase format.
    if new.record.flags != 0 or (old.kind, old.record.flags) not in (
        ("text", 2),
        ("formatted", 4),
    ):
        return False
    return old.record.model_copy(update={"flags": 0}) == new.record


def _verify(before: dict[tuple[str, str], _Table], after: dict[tuple[str, str], _Table]) -> None:
    if before.keys() != after.keys():
        raise TableExportError("Native table handles or layouts changed during conversion.")
    for key, source in before.items():
        result = after[key]
        left, right = source.report, result.report
        if (
            left.shape != right.shape
            or source.placement != result.placement
            or source.spans != result.spans
            or left.graphics.layer != right.graphics.layer
            or left.graphics.locked != right.graphics.locked
            or not source.linked_positions.issubset(result.linked_positions)
            or (left.graphics.linked is not None and right.graphics.linked is None)
            or (
                left.graphics.proxy is not None
                and (
                    right.graphics.proxy is None
                    or right.graphics.proxy.checked < left.graphics.proxy.checked
                )
            )
            or set(right.graphics.block.warnings) - set(left.graphics.block.warnings)
            or (
                HIDDEN_TABLE in right.graphics.warnings
                and HIDDEN_TABLE not in left.graphics.warnings
            )
        ):
            raise TableExportError("Native table layout, layer or display data changed.")
        for i, row in enumerate(left.rows, 1):
            for j, cell in enumerate(row, 1):
                if not _same_value(cell, right.rows[i - 1][j - 1]):
                    raise TableExportError(f"Native table cell R{i}C{j} changed during conversion.")


def export_dwg(source: Path, staged: Path) -> None:
    """Write to a private staging area. The caller publishes only after verification."""
    doc = ezdxf.readfile(source)
    try:
        before = _tables(doc, source)
    except TableExportError:
        raise
    except Exception as exc:
        raise TableExportError("Could not inspect the original native table.") from exc

    odafc.export_dwg(doc, str(staged))  # type: ignore[attr-defined]
    if not staged.is_file() or staged.stat().st_size == 0:
        raise ValueError("Converter produced no DWG drawing")
    if not before:
        return
    try:
        reopened = odafc.readfile(str(staged))  # type: ignore[attr-defined]
        _verify(before, _tables(reopened, staged))
    except TableExportError:
        raise
    except Exception as exc:
        raise TableExportError("Could not reopen and verify the native table in the DWG.") from exc
