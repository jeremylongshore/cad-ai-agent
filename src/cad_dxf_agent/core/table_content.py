"""Check the local TABLECONTENT copy without opening links or evaluating fields."""

from __future__ import annotations

from ezdxf.lldxf.const import DXFError

from ..models.revision_table import MAX_NATIVE_TEXT, LinkedTextCheck, NativeTable, TextMismatch

_ROUNDTRIP = "ACAD_XREC_ROUNDTRIP"
_BEGIN = (102, "ACAD_ROUNDTRIP_2008_TABLE_ENTITY")


def _content(entity):
    """Only accept the direct, owned object chain for this specific table."""
    dictionary = entity.get_extension_dict().dictionary
    record = dictionary[_ROUNDTRIP]
    if record.dxftype() != "XRECORD" or len(record.tags) > 65536:
        raise ValueError
    tags = record.tags
    if tags[0] != _BEGIN or tags[1].code != 360 or sum(t == _BEGIN for t in tags) != 1:
        raise ValueError
    # A second section (e.g. PRE2007_TABLE) may have its own 360 pointers.
    for tag in tags[2:]:
        if tag.code == 102:
            break
        if tag.code == 360:
            raise ValueError
    obj = entity.doc.entitydb[tags[1].value]
    if obj.dxftype() != "TABLECONTENT":
        raise ValueError
    owner = entity
    for child in (dictionary, record, obj):
        if (
            child.dxf.owner != owner.dxf.handle
            or entity.doc.entitydb.get(child.dxf.handle) is not child
        ):
            raise ValueError
        owner = child
    return obj


class _Grid:
    """Consume structural delimiters once. Never align cells by their text."""

    def __init__(self, data, count):
        if len(data) > 2048 + count * 512:
            raise ValueError
        self.tags = iter(data)

    def expect(self, *markers):
        for marker in markers:
            if next(self.tags) != marker:
                raise ValueError

    def through(self, end):
        for tag in self.tags:
            if tag == (309, end):
                return
            if tag in (
                (300, "CELL"),
                (300, "COLUMN"),
                (301, "ROW"),
                (309, "LINKEDTABLEDATACELL_END"),
            ) or (
                tag.code == 309
                and tag.value in ("TABLECELL_END", "TABLEROW_END", "TABLECOLUMN_END")
            ):
                raise ValueError
        raise ValueError

    def start(self, height, width):
        self.expect((100, "AcDbLinkedTableData"), (90, width))
        for _ in range(width):
            self.expect((300, "COLUMN"), (1, "LINKEDTABLEDATACOLUMN_BEGIN"))
            self.through("LINKEDTABLEDATACOLUMN_END")
            self.through("TABLECOLUMN_END")
        self.expect((91, height))

    def cell(self):
        self.expect((300, "CELL"), (1, "LINKEDTABLEDATACELL_BEGIN"))
        self.expect((90, 0), (300, ""), (91, 0), (301, "CUSTOMDATA"), (1, "DATAMAP_BEGIN"))
        self.through("DATAMAP_END")
        state, count = next(self.tags), next(self.tags)
        if state.code != 92 or count.code != 95:
            raise ValueError
        payload: list[tuple[int, object]] = []
        for tag in self.tags:
            if tag == (309, "LINKEDTABLEDATACELL_END"):
                break
            if tag in (
                (300, "CELL"),
                (301, "ROW"),
                (309, "TABLECELL_END"),
                (309, "LINKEDTABLEDATAROW_END"),
            ):
                raise ValueError
            if len(payload) >= 512:
                raise ValueError
            payload.append((tag.code, tag.value))
        else:
            raise ValueError
        self.through("FORMATTEDTABLEDATACELL_END")
        self.through("TABLECELL_END")
        if state.value or count.value < 0:
            return None
        if count.value == 0 and not payload:
            return "", ""
        if (
            count.value != 1
            or payload.count((309, "CELLCONTENT_END")) != 1
            or payload.count((300, "VALUE")) != 1
        ):
            return None
        return _text(payload)


def _text(payload):
    """Read one literal string. Pre-2007 records have no separate display."""
    if payload[:4] != [(302, "CONTENT"), (1, "CELLCONTENT_BEGIN"), (90, 1), (300, "VALUE")]:
        return None
    end = payload.index((309, "CELLCONTENT_END"))
    # Compare only one literal payload, apart from the trailing format metadata.
    value = payload[4:end]
    if value == [
        (93, 1),
        (90, 0),
        (91, 0),
        (94, 0),
        (300, ""),
        (302, ""),
        (304, "ACVALUE_END"),
        (91, 0),
    ]:
        return "", ""
    match value:
        case [
            (93, flags),
            (90, 4),
            (1, raw),
            (94, 0),
            (300, fmt),
            (302, display),
            (304, "ACVALUE_END"),
            (91, 0),
        ]:
            if not (
                (not fmt and flags in (0, 2, 6))
                or (fmt == "%tc1" and flags in (0, 4) and raw.isascii() and raw.isprintable())
            ):
                return None
        case [(90, 4), (1, raw), (91, 0)]:
            display = None
        case _:
            return None
    if not raw or "%<" in raw or "%<" in (display or ""):
        return None
    return raw, display


def _inspect(obj, table: NativeTable, checked_cells: set[tuple[int, int]]) -> LinkedTextCheck:
    height, width = table.shape
    grid = _Grid(obj.xtags.get_subclass("AcDbLinkedTableData"), height * width)
    grid.start(height, width)
    size = 0
    differences = []
    warnings = set()
    for r, row in enumerate(table.rows, 1):
        grid.expect((301, "ROW"), (1, "LINKEDTABLEDATAROW_BEGIN"), (90, width))
        for c, cell in enumerate(row, 1):
            pair = grid.cell()
            if cell.kind == "merged" and pair == ("", ""):
                continue
            if pair is None or not (cell.is_plain or cell.kind == "formatted"):
                warnings.add("Some linked cells need manual review in CAD.")
                continue
            raw, display = pair
            size += len(raw) + len(display or "")
            if size > MAX_NATIVE_TEXT * 2:
                raise ValueError
            checked_cells.add((r, c))
            stored = cell.value
            if cell.kind == "formatted" and cell.record and cell.record.raw:
                stored = cell.record.raw
            if raw != stored or (display is not None and display != cell.value):
                # Record one difference per address, even if both copies differ.
                raw_only = display is None or display == cell.value
                differences.append(
                    TextMismatch(
                        row=r,
                        column=c,
                        expected=stored if raw_only else cell.value,
                        found=[raw if raw_only else display],
                        sources=["stored" if raw_only else "displayed"],
                    )
                )
        grid.through("LINKEDTABLEDATAROW_END")
        grid.through("TABLEROW_END")
    grid.expect((92, 0))
    if next(grid.tags, None) is not None:
        raise ValueError
    return LinkedTextCheck(
        handle=obj.dxf.handle,
        checked=len(checked_cells),
        mismatches=differences,
        warnings=sorted(warnings),
    )


def check_content(
    entity, table: NativeTable, *, positions: set[tuple[int, int]] | None = None
) -> LinkedTextCheck | None:
    if not table.extension_data:
        return None
    try:
        if _ROUNDTRIP not in entity.get_extension_dict():
            return None
        checked_cells: set[tuple[int, int]] = set()
        check = _inspect(_content(entity), table, checked_cells)
        if positions is not None:
            positions.update(checked_cells)
        return check
    except (DXFError, ValueError, TypeError, AttributeError, LookupError, StopIteration):
        return LinkedTextCheck(
            handle=None,
            checked=0,
            mismatches=[],
            warnings=["Cannot verify the linked table owner, grid or contents. Check in CAD."],
        )
