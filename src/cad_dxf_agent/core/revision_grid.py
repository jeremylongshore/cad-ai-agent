"""Qualify a sheet-local, ruled revision grid without inferring new cells."""

from __future__ import annotations

from math import isfinite
from pathlib import Path

from ezdxf import bbox
from ezdxf.entities import MText, Text
from ezdxf.lldxf.tagger import ascii_tags_loader
from ezdxf.lldxf.tags import group_tags
from ezdxf.math import BoundingBox2d, Vec3

from ..models.revision_table import Cell, Preview, Row

HEADERS = ("REV", "DATE", "DESC", "BY")
_SUBCLASSES = {
    "LINE": ["AcDbEntity", "AcDbLine"],
    "TEXT": ["AcDbEntity", "AcDbText", "AcDbText"],
    "MTEXT": ["AcDbEntity", "AcDbMText"],
}
# Text limits in issue_revision assume at least these widths in millimetres.
_MIN_WIDTHS = (22, 33, 95, 20)
_PITCH = 10
_INSET = 2


def cell_text(entity: Text | MText) -> str:
    """Read the native value, preserving MTEXT formatting for exact comparison."""
    value = entity.text if isinstance(entity, MText) else entity.dxf.text
    if not isinstance(value, str):
        raise ValueError("Expected a native text value.")
    return value


def _plain(entity, column: int) -> bool:
    dxf = entity.dxf
    value = cell_text(entity)
    if (
        dxf.style != "Standard"
        or dxf.rotation
        or dxf.extrusion != (0, 0, 1)
        or value != value.strip()
        or not value.isascii()
        or not value.isprintable()
        or any(code in value for code in ("%<", "%%", "^", "\\", "{", "}"))
    ):
        return False
    if column == 2:
        return (
            entity.dxftype() == "MTEXT"
            and dxf.char_height == 2
            and dxf.attachment_point == 1
            and not dxf.width
            and not dxf.hasattr("text_direction")
            and not entity.has_columns
            and not dxf.bg_fill
            and dxf.flow_direction == 1
        )
    return (
        entity.dxftype() == "TEXT"
        and dxf.height == 2
        and dxf.width == 1
        and not any((dxf.oblique, dxf.halign, dxf.valign, dxf.text_generation_flag))
    )


def _raw_records(source: Path, entities: list) -> None:
    """Detect split values and duplicate tags or handles hidden by reader repair."""
    expected = {entity.dxf.handle: entity for entity in entities}
    found: set[str] = set()
    with source.open(encoding="utf-8") as stream:
        for record in group_tags(ascii_tags_loader(stream)):
            handles = [tag.value.strip().upper() for tag in record if tag.code == 5]
            for handle in handles:
                if handle not in expected:
                    continue
                entity = expected[handle]
                kind = entity.dxftype()
                codes = [tag.code for tag in record if tag.code != 100]
                subclasses = [tag.value for tag in record if tag.code == 100]
                tags = dict(record)
                if (
                    handle in found
                    or len(codes) != len(set(codes))
                    or subclasses != _SUBCLASSES[kind]
                    or tags.get(0) != kind
                    or tags.get(330) != entity.dxf.owner
                    or tags.get(67) != "1"
                    or tags.get(8) != entity.dxf.layer
                    or 3 in tags
                    or not {10, 20, 30}.issubset(tags)
                    or (kind == "MTEXT" and tags.get(71) != "1")
                    or (kind != "LINE" and tags.get(1) != cell_text(entity))
                ):
                    raise ValueError(f"Ambiguous or segmented native grid record {handle}.")
                found.add(handle)
    if len(found) != len(entities):
        raise ValueError("Missing or repeated native grid record.")


def _boundaries(layout, header: Vec3):
    """Start at the REV cell and derive the complete grid from its outer rules."""
    if not layout.is_any_paperspace or header.z or not all(map(isfinite, header)):
        raise ValueError("Use a zero-elevation paper-space revision grid.")
    corner = header + (-_INSET, _PITCH / 2, 0)
    verticals = []
    right = []
    for line in layout.query("LINE"):
        start, end = line.dxf.start, line.dxf.end
        if start.z or end.z:
            continue
        if start.x == end.x and max(start.y, end.y) == corner.y:
            verticals.append((start.x, min(start.y, end.y)))
        if start.y == end.y == corner.y and min(start.x, end.x) == corner.x:
            right.append(max(start.x, end.x))
    bottoms = [y for x, y in verticals if x == corner.x]
    if len(bottoms) != 1 or len(right) != 1:
        raise ValueError("Expected unique left and top revision grid rules.")
    bottom = bottoms[0]
    height = corner.y - bottom
    if not 2 * _PITCH <= height <= 101 * _PITCH or height % _PITCH:
        raise ValueError("Expected 1 to 100 revision rows at a 10 mm pitch.")
    count = int(height / _PITCH) - 1
    edges = sorted(x for x, y in verticals if y == bottom and corner.x <= x <= right[0])
    if (
        len(edges) != 5
        or edges[-1] != right[0]
        or any(edges[i + 1] - edges[i] < width for i, width in enumerate(_MIN_WIDTHS))
    ):
        raise ValueError("Check the five vertical grid rules and minimum column widths.")
    area = BoundingBox2d([(corner.x, bottom), (right[0], corner.y)])
    rules = {frozenset((Vec3(x, bottom, 0), Vec3(x, corner.y, 0))) for x in edges}
    rules.update(
        frozenset((Vec3(corner.x, y, 0), Vec3(right[0], y, 0)))
        for y in (corner.y - i * _PITCH for i in range(count + 2))
    )
    slots = {
        Vec3(x + _INSET, header.y - i * _PITCH, 0): (i, j)
        for i in range(count + 1)
        for j, x in enumerate(edges[:-1])
    }
    return area, rules, slots, count


def _grid(layout, header: Vec3) -> tuple[list[Row], list]:
    """Resolve native cells in sheet order and exclude overlaps, even on blank rows."""
    area, rules, slots, count = _boundaries(layout, header)
    handles = [[""] * 4 for _ in range(count)]
    entities = []
    for entity in layout:
        kind = entity.dxftype()
        dxf = entity.dxf
        if kind == "LINE" and frozenset((dxf.start, dxf.end)) in rules:
            rules.remove(frozenset((dxf.start, dxf.end)))
        elif kind in ("TEXT", "MTEXT") and dxf.insert in slots:
            row, column = slots.pop(dxf.insert)
            if not _plain(entity, column):
                raise ValueError(f"Unsupported grid text formatting at {dxf.handle}.")
            if row == 0:
                if cell_text(entity) != HEADERS[column]:
                    raise ValueError("Check the four grid headers.")
            else:
                handles[row - 1][column] = dxf.handle
        else:
            # Never expand a reference to decide if a sheet is safe to edit.
            if kind not in ("LINE", "TEXT", "MTEXT", "ARC", "CIRCLE", "LWPOLYLINE"):
                raise ValueError(f"Cannot exclude overlap with {kind} on the grid sheet.")
            # Empty labels have no rendered extents. Only a plain, unlinked
            # blank outside the rectangle can belong to a separate schedule.
            if (
                kind in ("TEXT", "MTEXT")
                and not cell_text(entity)
                and _plain(entity, 2 if kind == "MTEXT" else 0)
                and not entity.has_extension_dict
                and not entity.xdata
                and not entity.get_reactors()
                and all(map(isfinite, dxf.insert))
                and not area.inside(dxf.insert)
            ):
                continue
            bounds = bbox.extents([entity])
            if bounds.has_data and not area.has_overlap(BoundingBox2d(bounds)):
                continue
            raise ValueError(f"Ambiguous or overlapping grid geometry at {dxf.handle}.")
        layer = layout.doc.layers.get(dxf.layer) if dxf.layer in layout.doc.layers else None
        if (
            dxf.owner != layout.block_record_handle
            or not dxf.paperspace
            or dxf.invisible
            or "|" in dxf.layer
            or layer is None
            or layer.is_frozen()
            or layer.is_off()
            or not layer.dxf.plot
        ):
            raise ValueError(f"Check grid ownership and visibility at {dxf.handle}.")
        entities.append(entity)
    if rules or slots:
        raise ValueError("Expected a complete ruled grid with four native cells per row.")
    return [(r[0], r[1], r[2], r[3]) for r in handles], entities


def suggest_grid(layout, cells: list[Cell]) -> list[Row]:
    """Only prefill an unambiguous mapping. Issuance separately verifies raw records."""
    if not layout.is_any_paperspace or layout.doc.units != 4 or layout.doc.dxfversion < "AC1021":
        return []
    headers = [c for c in cells if c.entity == "TEXT" and c.text == HEADERS[0]]
    if len(headers) != 1:
        return []
    try:
        rows, entities = _grid(layout, Vec3(headers[0].position))
    except ValueError:
        return []
    if any(layout.doc.layers.get(e.dxf.layer).is_locked() for e in entities):
        return []
    return rows


def grid_entities(layout, preview: Preview, source: Path) -> list:
    """Reconstruct the bounds independently of the supplied row count."""
    header = Vec3(preview.current[0][0].position) + (0, _PITCH, 0)
    rows, entities = _grid(layout, header)
    if [list(row) for row in rows] != [[c.handle for c in row] for row in preview.current]:
        raise ValueError("Grid handles differ from the complete mapped row order.")
    _raw_records(source, entities)
    return entities
