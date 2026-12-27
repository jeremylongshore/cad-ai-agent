"""Add approved TEXT records to an empty row without rewriting unrelated records."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import BinaryIO

from ..models.revision_table import FIELDS, FieldChange, Preview
from .revision_frame import check_entry, revision_frames

_POINTERS = {5, 105, 1005, 480, 481, *range(320, 370), *range(390, 400)}
_HEADERS = ("REV", "DATE", "DESCRIPTION", "BY")


def _record(tags, entity):
    kind = entity.dxftype()
    codes = [k for k, _ in tags if k != 100]
    seen = set()
    for code in codes:
        if code in seen and not (kind == "LWPOLYLINE" and code in (10, 20, 40, 41, 42, 91)):
            raise ValueError("Duplicate group in revision frame record.")
        seen.add(code)
    values = dict(tags)
    d = entity.dxf
    if (
        values.get(0) != kind
        or values.get(5) != d.handle
        or values.get(330) != d.owner
        or values.get(8) != d.layer
        or int(values.get(67, "0")) != int(d.paperspace)
        or (kind == "TEXT" and (values.get(1) != d.text or 3 in values))
        or (
            kind == "LWPOLYLINE"
            and (codes.count(10) != 4 or codes.count(20) != 4 or int(values.get(90, "0")) != 4)
        )
    ):
        raise ValueError("Ambiguous revision frame record.")


def _scan(doc, source, entities, frame):
    """Find byte offsets in the original stream, before any reader repairs."""
    expected = {e.dxf.handle: e for e in entities}
    largest = max(int(h, 16) for h in doc.entitydb)
    seed = None
    offset = None
    found = set()
    record: list[tuple[int, str]] = []
    handle = ""
    want_seed = False
    section = ""
    with source.open("rb") as f:
        while True:
            pos = f.tell()
            line = f.readline(1024)
            if not line:
                break
            raw = f.readline(65538)
            if not line.endswith(b"\n") or not line.strip().isdigit() or not raw.endswith(b"\n"):
                raise ValueError("Expected complete UTF-8 DXF pairs.")
            code = int(line)
            value = raw.removesuffix(b"\n").removesuffix(b"\r").decode("utf-8")
            if code == 0:
                if handle in expected:
                    if section not in ("BLOCKS", "ENTITIES"):
                        raise ValueError("Unexpected revision frame section.")
                    _record(record, expected[handle])
                    if handle in found:
                        raise ValueError("Duplicate revision frame handle.")
                    found.add(handle)
                    if handle == frame:
                        offset = pos
                if value in ("SECTION", "ENDSEC"):
                    section = ""
                record = []
                handle = ""
            if code == 2 and record == [(0, "SECTION")]:
                section = value
            if want_seed:
                if code != 5 or seed or not re.fullmatch("[a-fA-F0-9]{1,16}", value.strip()):
                    raise ValueError("Invalid or duplicated DXF handle seed.")
                seed = (pos + len(line), f.tell(), int(value, 16))
                want_seed = False
            elif code in _POINTERS:
                ref = value.strip().upper()
                if re.fullmatch("[A-F0-9]{1,16}", ref):
                    largest = max(largest, int(ref, 16))
                if code in (5, 105):
                    if handle and (handle in expected or ref in expected):
                        raise ValueError("Ambiguous revision frame handle.")
                    handle = ref
            if code == 9 and value == "$HANDSEED":
                if section != "HEADER":
                    raise ValueError("Misplaced DXF handle seed.")
                want_seed = True
            if len(record) > 65536:
                raise ValueError("Oversize DXF record in revision sheet.")
            record.append((code, value.strip() if code in _POINTERS else value))
    if found != expected.keys() or seed is None or offset is None or seed[1] >= offset:
        raise ValueError("Missing frame records or DXF handle seed.")
    first = max(seed[2], largest + 1)
    if first + 4 >= 2**64:
        raise ValueError("No room for new DXF handles.")
    return seed, offset, first


def qualify_frame(doc, preview: Preview, source: Path, protected: set[str]):
    if not preview.destination or not preview.template or preview.problems:
        raise ValueError("Blocked revision frame preview.")
    layout = doc.layout(preview.selection.layout)
    ((table, entities),) = [
        pair for pair in revision_frames(layout) if pair[0].target == preview.selection.target
    ]
    if (
        table.problems
        or check_entry(preview.selection.entry)
        or table.cells != [cell for row in preview.current for cell in row]
        or any(c.handle or c.text for c in preview.current[preview.destination - 1])
    ):
        raise ValueError("The proposed revision row is not empty or no longer matches the frame.")
    if any(e.dxf.layer.upper() in protected for e in entities):
        raise ValueError("Protected revision frame layer.")
    return _scan(doc, source, entities, table.target)


def write_frame(
    doc, source: Path, stream: BinaryIO, preview: Preview, plan
) -> tuple[list[FieldChange], str]:
    """Only advance HANDSEED and insert the new entities after the frame."""
    assert preview.destination
    (start, stop, _), offset, first = plan
    digest = hashlib.sha256()
    layout = doc.layout(preview.selection.layout)
    changes = []

    def emit(data):
        stream.write(data)
        digest.update(data)

    with source.open("rb") as original:

        def copy_until(end):
            while original.tell() < end:
                block = original.read(min(end - original.tell(), 1024 * 1024))
                if not block:
                    raise ValueError("Incomplete source DXF.")
                emit(block)

        copy_until(start)
        newline = b"\r\n" if original.read(stop - start).endswith(b"\r\n") else b"\n"
        emit(f"{first + 4:X}".encode() + newline)
        copy_until(offset)
        row = preview.current[preview.destination - 1]
        for i, (cell, key, tag) in enumerate(zip(row, FIELDS, _HEADERS, strict=True)):
            x, y, _ = cell.position
            handle = f"{first + i:X}"
            text = getattr(preview.selection.entry, key)
            tags = [
                (0, "TEXT"),
                (5, handle),
                (330, layout.block_record_handle),
                (100, "AcDbEntity"),
            ]
            if layout.is_any_paperspace:
                tags.append((67, 1))
            tags.extend(
                [
                    (8, cell.layer),
                    (100, "AcDbText"),
                    (10, x),
                    (20, y - 1),
                    (30, 0),
                    (40, 2),
                    (1, text),
                    (7, cell.style),
                    (11, x),
                    (21, y),
                    (31, 0),
                    (100, "AcDbText"),
                    (73, 2),
                ]
            )
            for code, value in tags:
                emit(f"{code:3}".encode() + newline + str(value).encode("ascii") + newline)
            changes.append(FieldChange(tag=tag, handle=handle, before="", after=text))
        copy_until(source.stat().st_size)
    return changes, digest.hexdigest()


def check_frame(doc, preview: Preview, changes: list[FieldChange]) -> None:
    assert preview.destination
    layout = doc.layout(preview.selection.layout)
    (table,) = [t for t, _ in revision_frames(layout) if t.target == preview.selection.target]
    expected = [c for row in preview.current for c in row]
    for i, change in enumerate(changes, 4 * (preview.destination - 1)):
        expected[i] = expected[i].model_copy(update={"handle": change.handle, "text": change.after})
    if table.problems or table.cells != expected:
        raise ValueError("Revision frame readback differs from the approved fields.")
