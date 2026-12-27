"""Compare cell values with independently stored block and proxy text anchors."""

from __future__ import annotations

import math
import struct
from bisect import bisect_right
from collections import defaultdict
from itertools import accumulate

from ezdxf.lldxf.const import DXFKeyError
from ezdxf.lldxf.tags import group_tags
from ezdxf.proxygraphic import ProxyGraphicTypes as Command

from ..models.revision_table import (
    MAX_NATIVE_CELLS,
    MAX_NATIVE_TEXT,
    NativeGraphics,
    NativeTable,
    NativeVersion,
    TextCheck,
    TextMismatch,
)
from ..settings import settings
from .revision_visibility import entity_plot_problem, plot_problem

EXTENSION_WARNING = "Check linked and extension data in CAD."
HIDDEN_TABLE = "Table hidden or layer missing."


def single_tag(tags, code: int, default=None):
    values = [v for k, v in tags if k == code]
    if len(values) > 1:
        raise ValueError(f"Repeated group {code} in native table.")
    return values[0] if values else default


def _edges(header, code, count):
    lengths = [v for k, v in header if k == code]
    bounds = list(accumulate(lengths, initial=0.0))
    if len(lengths) != count or any(
        not math.isfinite(end) or end <= start
        for start, end in zip(bounds[:-1], bounds[1:], strict=True)
    ):
        raise ValueError("Invalid grid dimensions.")
    return bounds


class NativeTableGrid:
    """Map local insertion points to cell addresses, including merged titles."""

    def __init__(self, header, tags, table):
        rows, cols = table.shape
        self.x = _edges(header, 142, cols)
        self.y = _edges(header, 141, rows)
        self.owners: dict[tuple[int, int], tuple[int, int]] = {}
        for index, group in enumerate(group_tags(tags, splitcode=171)):
            r, c = divmod(index, cols)
            if table.rows[r][c].kind == "merged":
                if (r, c) not in self.owners:
                    raise ValueError("Unclaimed merged position.")
                continue
            width, height = single_tag(group, 175, 1), single_tag(group, 176, 1)
            if not (0 < width <= cols - c and 0 < height <= rows - r):
                raise ValueError("Invalid span.")
            for i in range(r, r + height):
                for j in range(c, c + width):
                    if (i, j) in self.owners:
                        raise ValueError("Overlapping spans.")
                    self.owners[i, j] = (r, c)

    def address(self, point):
        x, y, z = point
        y = -y
        if z != 0 or not (0 < x < self.x[-1] and 0 < y < self.y[-1]):
            return None
        i, j = bisect_right(self.y, y) - 1, bisect_right(self.x, x) - 1
        owner = self.owners[i, j]
        # A centered title can land on a seam inside one merged cell.
        if (x == self.x[j] and self.owners[i, j - 1] != owner) or (
            y == self.y[i] and self.owners[i - 1, j] != owner
        ):
            return None
        return owner


def _hidden(doc, layer):
    return (
        layer not in doc.layers
        or doc.layers.get(layer).is_off()
        or doc.layers.get(layer).is_frozen()
    )


def _block_labels(entity, header, name, warnings, plot_issues):
    doc = entity.doc
    block = doc.blocks.get(name) if name else None
    if (
        not block
        or block.block_record_handle != single_tag(header, 343)
        or block.base_point != (0, 0, 0)
        or block.block.dxf.flags & 12
    ):
        raise ValueError("Unverified graphics block.")
    for i, e in enumerate(block):
        if i >= 4 * MAX_NATIVE_CELLS or e.dxf.owner != block.block_record_handle:
            raise ValueError("Invalid block contents.")
        # Keep one actionable example even when a whole grid is suppressed.
        if (
            plot_issues is not None
            and not plot_issues
            and e.dxftype() in ("LINE", "MTEXT")
            and (problem := entity_plot_problem(e))
        ):
            plot_issues.append(problem)
        if e.dxftype() == "LINE":
            continue
        if e.dxftype() != "MTEXT":
            warnings.add("Additional block geometry needs CAD review.")
            continue
        if doc.entitydb.get(e.dxf.handle) is not e:
            raise ValueError("Ambiguous graphics handle.")
        if e.dxf.invisible or _hidden(doc, e.dxf.layer):
            warnings.add("Hidden or missing text layers need CAD review.")
        if e.dxf.extrusion != (0, 0, 1) or e.get_rotation() or e.has_columns:
            raise ValueError("Unsupported text placement.")
        yield e.dxf.insert, e.text, e.dxf.handle


def _text(data, unicode, encoding):
    # TEXT2 starts with the anchor, normal and baseline. Inspect only these and
    # the first terminated string. Do not instantiate fonts or execute graphics.
    coords = struct.unpack_from("<9d", data)
    if coords[3:] != (0, 0, 1, 1, 0, 0):
        raise ValueError("Unexpected text axes.")
    step = 2 if unicode else 1
    end = next((i for i in range(72, len(data), step) if data[i : i + step] == bytes(step)), None)
    if end is None or ((end + step + 3) & ~3) + (76 if unicode else 60) > len(data):
        raise ValueError("Incomplete text record.")
    value = data[72:end].decode("utf-16le" if unicode else encoding)
    return coords[:3], value


def _planar_rotation(header, reference) -> float:
    # AcDbTable stores a direction independently of the block's angle. ODA
    # can retain conflicting values and build the proxy from the angle alone.
    if any(k not in (100, 2, 10, 50, 210) for k, _ in reference):
        raise ValueError("Unsupported table placement.")
    if single_tag(reference, 210, (0, 0, 1)) != (0, 0, 1):
        raise ValueError("Non-planar table.")
    insert = single_tag(reference, 10)
    direction = single_tag(header, 11)
    angle = single_tag(reference, 50, 0.0)
    if insert is None or len(insert) != 3 or not all(map(math.isfinite, insert)):
        raise ValueError("Missing table insertion.")
    if direction is None or not math.isfinite(angle):
        raise ValueError("Missing table direction.")
    degrees: float = angle % 360.0
    if degrees == 360:  # A tiny negative angle can round up at the wrap point.
        degrees = 0.0
    radians = math.radians(degrees)
    expected = (math.cos(radians), math.sin(radians), 0)
    if not all(
        math.isclose(a, b, rel_tol=0, abs_tol=1e-12)
        for a, b in zip(direction, expected, strict=True)
    ):
        raise ValueError("Inconsistent table rotation.")
    return degrees


def _proxy_labels(entity, reference, attrs, rotation):
    data = entity.proxy_graphic
    if len(data) > 8 * 1024 * 1024:
        raise ValueError("Oversize cache.")
    size, count = struct.unpack_from("<II", data)
    declared = [v for k, v in attrs if k in (92, 160)]
    if declared != [size] or size != len(data) or not 0 < count <= 16 * MAX_NATIVE_CELLS:
        raise ValueError("Invalid cache header.")
    insert = single_tag(reference, 10)
    offset = 8
    active = aligned = False
    for _ in range(count):
        length, code = struct.unpack_from("<II", data, offset)
        if length < 8 or length % 4 or offset + length > size:
            raise ValueError("Invalid cache frame.")
        payload = data[offset + 8 : offset + length]
        if code == Command.PUSH_MATRIX:
            if active:
                raise ValueError("Nested proxy transform.")
            matrix = struct.unpack("<16d", payload)
            # ODA appends an empty identity transform after the table. Only
            # ignore it if the very next frame closes it without drawing.
            if (
                rotation is not None
                and matrix == (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
                and struct.unpack_from("<II", data, offset + length) == (8, Command.POP_MATRIX)
            ):
                active = True
                offset += length
                continue
            # The grid and all text anchors are already local. Verify the
            # complete rigid transform without rotating the anchors twice.
            angle = math.radians(rotation or 0)
            c, s = math.cos(angle), math.sin(angle)
            axes = matrix[:3] + matrix[4:7] + matrix[8:11] + matrix[12:]
            expected = (c, -s, 0, s, c, 0, 0, 0, 1, 0, 0, 0, 1)
            tolerance = 1e-12 if rotation is not None else 0
            if not all(
                math.isclose(a, b, abs_tol=tolerance, rel_tol=0)
                for a, b in zip(axes, expected, strict=True)
            ):
                raise ValueError("Transformed cache.")
            active = True
            aligned = insert is not None and all(
                math.isclose(a, b, abs_tol=1e-8, rel_tol=0)
                for a, b in zip(matrix[3:12:4], insert, strict=True)
            )
        elif code == Command.POP_MATRIX:
            if not active or payload:
                raise ValueError("Unbalanced cache.")
            active = aligned = False
        elif code in (Command.TEXT2, Command.UNICODE_TEXT2):
            if not aligned:
                raise ValueError("Misplaced cached text.")
            point, value = _text(payload, code == Command.UNICODE_TEXT2, entity.doc.encoding)
            yield point, value, f"byte {offset}"
        elif code not in (
            Command.ATTRIBUTE_TRUE_COLOR,
            Command.ATTRIBUTE_LINEWEIGHT,
            Command.ATTRIBUTE_LINETYPE,
            Command.POLYLINE_WITH_NORMALS,
        ):
            raise ValueError("Unsupported cache record.")
        offset += length
    if offset != size or active:
        raise ValueError("Incomplete cache.")


def _unavailable(reason):
    return TextCheck(checked=0, mismatches=[], warnings=[reason])


def _compare(table, grid, labels, warnings, failure):
    observed = defaultdict(list)
    size = 0
    try:
        for n, (point, value, source) in enumerate(labels):
            size += len(value)
            if size > MAX_NATIVE_TEXT or n >= MAX_NATIVE_CELLS:
                raise ValueError("Excess text.")
            address = grid.address(point)
            if address is None:
                warnings.add("Text outside a cell or on a boundary needs CAD review.")
            else:
                observed[address].append((value, source))
    except (ValueError, TypeError, AttributeError, LookupError, struct.error, OverflowError):
        return _unavailable(failure)
    includes_formats = any(c.kind == "formatted" for row in table.rows for c in row)
    checked = 0
    differences = []
    for r, row in enumerate(table.rows):
        for c, cell in enumerate(row):
            if not cell.is_plain and cell.kind != "formatted":
                if cell.kind != "merged":
                    warnings.add(
                        "Only plain text and blanks are checked."
                        if not includes_formats
                        else "Only plain text, supported formatted text and blanks are checked."
                    )
                continue
            checked += 1
            records = observed.get((r, c), [])
            values = [value for value, _ in records]
            if values != ([cell.value] if cell.value else []):
                differences.append(
                    TextMismatch(
                        row=r + 1,
                        column=c + 1,
                        expected=cell.value,
                        found=values,
                        sources=[source for _, source in records],
                    )
                )
    return TextCheck(checked=checked, mismatches=differences, warnings=sorted(warnings))


def check_graphics(
    entity, table: NativeTable, header, tags, reference, *, version: NativeVersion
) -> NativeGraphics:
    warnings = []
    doc = entity.doc
    locked = None
    plot_issues: list[str] | None = [] if version >= 6 else None
    try:
        attrs = entity.xtags.get_subclass("AcDbEntity")
        layer = single_tag(attrs, 8, "")
        if layer in doc.layers:
            locked = doc.layers.get(layer).is_locked()
        if layer.upper() in settings.protected_layers:
            warnings.append("Protected table layer.")
        if _hidden(doc, layer) or single_tag(attrs, 60, 0):
            warnings.append(HIDDEN_TABLE)
        if plot_issues is not None and (
            problem := plot_problem(doc, layer, single_tag(attrs, 60, 0))
        ):
            plot_issues.append(problem)
    except (DXFKeyError, ValueError):
        layer = ""
        attrs = []
        warnings.append("Cannot identify table layer.")
    if table.extension_data:
        warnings.append(EXTENSION_WARNING)
    proxy = None
    rotation = None
    try:
        if version >= 5:
            rotation = _planar_rotation(header, reference)
        elif single_tag(header, 11) != (1, 0, 0) or any(
            k not in (100, 2, 10) for k, _ in reference
        ):
            raise ValueError("Unsupported table transform.")
        grid = NativeTableGrid(header, tags, table)
    except (ValueError, TypeError, OverflowError):
        block = _unavailable("Cannot map table dimensions, spans or transform.")
        if table.proxy_graphics:
            proxy = block
    else:
        notes: set[str] = set()
        block = _compare(
            table,
            grid,
            _block_labels(entity, header, table.graphics_block, notes, plot_issues),
            notes,
            "Cannot verify the graphics block or its text placement.",
        )
        if table.proxy_graphics:
            proxy = _compare(
                table,
                grid,
                _proxy_labels(entity, reference, attrs, rotation),
                set(),
                "Unsupported or incomplete proxy text. Check in CAD.",
            )
        elif any(k in (92, 160, 310) for k, _ in attrs):
            warnings.append("Declared proxy graphics unavailable.")
    return NativeGraphics(
        layer=layer,
        locked=locked,
        warnings=warnings,
        block=block,
        proxy=proxy,
        rotation_degrees=rotation,
        plot_issue=plot_issues[0] if plot_issues else None,
    )
