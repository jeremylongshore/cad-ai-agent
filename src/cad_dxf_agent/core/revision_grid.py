"""Qualify a sheet-local, two-row revision grid without inferring new cells."""

from __future__ import annotations

from pathlib import Path

from ezdxf import bbox
from ezdxf.lldxf.tagger import ascii_tags_loader
from ezdxf.lldxf.tags import group_tags
from ezdxf.math import BoundingBox2d, Vec3

from ..models.revision_table import Preview
from .revision_table import cell_text

HEADERS = ("REV", "DATE", "DESC", "BY")
_SUBCLASSES = {
    "LINE": ["AcDbEntity", "AcDbLine"],
    "TEXT": ["AcDbEntity", "AcDbText", "AcDbText"],
    "MTEXT": ["AcDbEntity", "AcDbMText"],
}
_X = (2, 24, 57, 152)
_Y = (25, 15, 5)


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


def grid_entities(layout, preview: Preview, source: Path) -> list:
    """Resolve the complete ruled rectangle relative to the first mapped row."""
    if not layout.is_any_paperspace or len(preview.current) != 2:
        raise ValueError("Map both rows of the paper-space revision grid in order.")
    origin = Vec3(preview.current[0][0].position) - (_X[0], _Y[1], 0)
    if origin.z:
        raise ValueError("The paper-space grid must have zero elevation.")
    area = BoundingBox2d([origin, origin + (170, 30, 0)])
    rules = {frozenset((origin + (x, 0, 0), origin + (x, 30, 0))) for x in (0, 22, 55, 150, 170)}
    rules.update(frozenset((origin + (0, y, 0), origin + (170, y, 0))) for y in (0, 10, 20, 30))
    slots = {origin + (x, y, 0): (i, j) for i, y in enumerate(_Y) for j, x in enumerate(_X)}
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
            elif dxf.handle != preview.current[row - 1][column].handle:
                raise ValueError("Grid handles differ from the mapped row order.")
        else:
            # Never expand a reference to decide if a sheet is safe to edit.
            if kind not in ("LINE", "TEXT", "MTEXT", "ARC", "CIRCLE", "LWPOLYLINE"):
                raise ValueError(f"Cannot exclude overlap with {kind} on the grid sheet.")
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
        raise ValueError("Expected all nine ruling lines and twelve grid cells.")
    _raw_records(source, entities)
    return entities
