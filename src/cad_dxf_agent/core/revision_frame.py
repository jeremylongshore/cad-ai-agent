"""Recognize revision frames whose unused rows have no text entities."""

from __future__ import annotations

import re
from math import isfinite

from ezdxf import bbox
from ezdxf.lldxf.const import DXFError
from ezdxf.math import BoundingBox2d

from ..models.revision_table import Cell, RevisionEntry, Table
from ..settings import settings

_HEADERS = ("REV", "DATE", "DESCRIPTION", "BY")
_LIMITS = (6, 10, 24, 6)
_MIN_WIDTHS = (21, 33, 75, 21)
_TOL = 1e-6
_NAME = re.compile(r"[A-Za-z0-9_. -]{1,100}")


def _near(a, b):
    return abs(a - b) < _TOL


def _literal(value: str, limit: int) -> bool:
    return (
        0 < len(value) <= limit
        and value == value.strip()
        and value.isascii()
        and value.isprintable()
        and not any(s in value for s in ("%<", "%%", "^", "\\", "{", "}"))
    )


def check_entry(entry: RevisionEntry) -> list[str]:
    return [
        f"Use plain ASCII text up to {limit} characters for {field}."
        for (field, value), limit in zip(entry.model_dump().items(), _LIMITS, strict=True)
        if not _literal(value, limit)
    ]


def _rectangle(e):
    if (
        not e.closed
        or len(e) != 4
        or e.has_arc
        or e.has_width
        or e.dxf.thickness
        or e.dxf.elevation
        or e.dxf.extrusion != (0, 0, 1)
    ):
        raise ValueError
    points = [(float(x), float(y)) for x, y in e.get_points("xy")]
    if not all(isfinite(n) for p in points for n in p) or len(set(points)) != 4:
        raise ValueError
    left, right = sorted({x for x, _ in points})
    bottom, top = sorted({y for _, y in points})
    if any(
        x != u and y != v for (x, y), (u, v) in zip(points, points[1:] + points[:1], strict=True)
    ):
        raise ValueError
    return left, bottom, right, top


def _text(e, header, col):
    d = e.dxf
    if (
        d.height != 2
        or d.width != 1
        or d.oblique
        or d.halign
        or d.valign != 2
        or d.rotation
        or d.text_generation_flag
        or d.extrusion != (0, 0, 1)
        or d.thickness
        or d.style != header.dxf.style
        or d.layer != header.dxf.layer
        or d.insert.z
        or not _near(d.insert.x, d.align_point.x)
        or not _near(d.insert.y, d.align_point.y - 1)
        or not _literal(d.text, _LIMITS[col])
    ):
        raise ValueError


def _outside(e, area):
    # Outer sheet borders can share an edge with the frame. Test their segments
    # individually, since their overall bounding boxes enclose the entire sheet.
    kind = e.dxftype()
    if kind == "LWPOLYLINE" and not e.has_width and not e.has_arc and e.dxf.extrusion == (0, 0, 1):
        points = list(e.get_points("xy"))
        if e.closed:
            points += points[:1]
        return len(points) > 1 and all(
            not area.has_overlap(BoundingBox2d([a, b]))
            for a, b in zip(points, points[1:], strict=False)
        )
    if kind == "INSERT":
        block = e.block()
        if (
            block is None
            or e.mcount != 1
            or block.block.is_xref
            or block.block.is_xref_overlay
            or len(block) > 1000
            or any(
                sub.dxftype()
                not in {"LINE", "TEXT", "MTEXT", "CIRCLE", "ARC", "LWPOLYLINE", "ATTDEF", "HATCH"}
                for sub in block
            )
        ):
            return False
    elif kind not in {"LINE", "TEXT", "MTEXT", "CIRCLE", "ARC", "LWPOLYLINE", "HATCH"}:
        return False
    bounds = bbox.extents([e])
    return bounds.has_data and not area.has_overlap(BoundingBox2d(bounds))


def _eligible(layout, entities):
    problems = []
    for e in entities:
        d = e.dxf
        if (
            d.owner != layout.block_record_handle
            or layout.doc.entitydb.get(d.handle) is not e
            or bool(d.paperspace) != layout.is_any_paperspace
            or d.invisible
            or e.has_extension_dict
            or e.get_reactors()
            or e.xdata
            or d.layer.upper() == "DEFPOINTS"
            or not _NAME.fullmatch(d.layer)
        ):
            raise ValueError
        layer = layout.doc.layers.get(d.layer)
        if layer.is_off() or layer.is_frozen() or not layer.dxf.plot:
            raise ValueError
        if layer.is_locked() or d.layer.upper() in settings.protected_layers:
            problems.append(f"Locked or protected revision frame layer {d.layer}")
    return list(dict.fromkeys(problems))


def _frame(layout, frame, header):
    left, bottom, right, top = _rectangle(frame)
    a = header.dxf.align_point
    pitch = 2 * (top - a.y)
    if not _near(a.x, left + 1.5) or not 8 <= pitch <= 12:
        raise ValueError
    count = round((top - bottom) / pitch) - 1
    if not 1 <= count <= 100 or not _near(top - (count + 1) * pitch, bottom):
        raise ValueError
    style = layout.doc.styles.get(header.dxf.style).dxf
    if (
        not _NAME.fullmatch(header.dxf.style)
        or style.font.lower() not in {"arial.ttf", "txt", "txt.shx"}
        or style.width != 1
        or style.oblique
        or style.height
        or style.bigfont
        or style.generation_flags
        or style.flags
    ):
        raise ValueError
    area = BoundingBox2d([(left + _TOL, bottom + _TOL), (right - _TOL, top - _TOL)])
    entities = [frame]
    verticals = []
    horizontals = []
    texts = []
    for e in layout:
        if e is frame:
            continue
        if e.dxftype() == "LINE":
            p, q = e.dxf.start, e.dxf.end
            if not (p.z or q.z or e.dxf.thickness):
                if (
                    _near(p.x, q.x)
                    and left < p.x < right
                    and _near(min(p.y, q.y), bottom)
                    and _near(max(p.y, q.y), top)
                ):
                    verticals.append(p.x)
                    entities.append(e)
                    continue
                if (
                    _near(p.y, q.y)
                    and bottom < p.y < top
                    and _near(min(p.x, q.x), left)
                    and _near(max(p.x, q.x), right)
                ):
                    horizontals.append(p.y)
                    entities.append(e)
                    continue
        if (
            e.dxftype() == "TEXT"
            and e.dxf.hasattr("align_point")
            and area.inside(e.dxf.align_point)
        ):
            texts.append(e)
            entities.append(e)
        elif not _outside(e, area):
            raise ValueError
    xs = [left, *sorted(verticals), right]
    if len(xs) != 5 or any(
        b - a + _TOL < w for a, b, w in zip(xs[:-1], xs[1:], _MIN_WIDTHS, strict=True)
    ):
        raise ValueError
    if len(horizontals) != count or any(
        not _near(y, top - i * pitch) for i, y in enumerate(sorted(horizontals, reverse=True), 1)
    ):
        raise ValueError
    labels = {}
    for e in texts:
        p = e.dxf.align_point
        (col,) = [j for j, x in enumerate(xs[:-1]) if _near(p.x, x + 1.5)]
        row = round((a.y - p.y) / pitch)
        if (
            p.z
            or not 0 <= row <= count
            or not _near(p.y, a.y - row * pitch)
            or (row, col) in labels
            or (not row and e.dxf.text != _HEADERS[col])
        ):
            raise ValueError
        _text(e, header, col)
        labels[row, col] = e
    if any((0, j) not in labels for j in range(4)):
        raise ValueError
    cells = []
    rows = []
    for r in range(1, count + 1):
        keys = (f"R{r}C1", f"R{r}C2", f"R{r}C3", f"R{r}C4")
        rows.append(keys)
        for c, key in enumerate(keys):
            old = labels.get((r, c))
            cells.append(
                Cell(
                    key=key,
                    handle=old.dxf.handle if old else "",
                    entity="TEXT",
                    layer=header.dxf.layer,
                    style=header.dxf.style,
                    text=old.dxf.text if old else "",
                    position=(xs[c] + 1.5, a.y - r * pitch, 0.0),
                    problems=[],
                )
            )
    return Table(
        kind="framed",
        layout=layout.name,
        target=frame.dxf.handle,
        cells=cells,
        suggested_rows=rows,
        problems=_eligible(layout, entities),
    ), entities


def revision_frames(layout):
    """Bound recognition work and omit ambiguous candidates from inventory."""
    if layout.doc.units != 4 or layout.doc.dxfversion < "AC1021" or len(layout) > 10000:
        return
    headers = [
        e for e in layout.query("TEXT") if e.dxf.text == "REV" and e.dxf.hasattr("align_point")
    ]
    if not headers or len(headers) > 8:
        return
    candidates = []
    for frame in layout.query("LWPOLYLINE"):
        try:
            left, _, _, top = _rectangle(frame)
            (header,) = [
                e
                for e in headers
                if _near(e.dxf.align_point.x, left + 1.5) and 4 <= top - e.dxf.align_point.y <= 6
            ]
            candidates.append((frame, header))
            if len(candidates) > 8:
                return
        except (ValueError, ArithmeticError, LookupError, DXFError, AttributeError, TypeError):
            continue
    for frame, header in candidates:
        try:
            yield _frame(layout, frame, header)
        except (ValueError, ArithmeticError, LookupError, DXFError, AttributeError, TypeError):
            continue
