"""Approve one native title-block row, retaining the rest of the DXF byte for byte."""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

import ezdxf
from ezdxf.entities import Insert

from ..models.config_schema import RuleConfig
from ..models.revision_table import (
    FIELDS,
    FieldChange,
    IssueReceipt,
    Preview,
    RowApproval,
)
from ..settings import settings
from .dimensions import inspect_dimensions
from .pdf_measure import parse_evidence_json
from .plan_converter import drawing_digest
from .review import MAX_EVIDENCE, MAX_SOURCE, ReviewError, check_files, operation
from .revision_table import replay_table
from .save_as import check_save_path

# Qualified ISSUE_BOX, in millimetres. Each row has four left-aligned,
# single-line 2 mm fields. Leave space between columns for letter bearings.
_COLUMNS = (("REV", 0, 6), ("DATE", 20, 10), ("DESC", 57, 28), ("BY", 145, 6))
_FILES = ("issued.dxf", "preview.json", "receipt.json")


def _ordinary(entity) -> None:
    if entity.has_extension_dict or entity.xdata or entity.get_reactors():
        raise ValueError("Extended or linked title-block data requires manual review.")


def _check_layer(doc, entity, protected: set[str]) -> None:
    layer = entity.dxf.layer
    if layer.upper() in protected:
        raise ValueError(f"Protected layer {layer}")
    if layer not in doc.layers or doc.layers.get(layer).is_locked():
        raise ValueError(f"Missing or locked layer {layer}")


def _plain_cell(entity, point) -> bool:
    dxf = entity.dxf
    return (
        dxf.insert.isclose(point)
        and dxf.style == "Standard"
        and dxf.height == 2
        and dxf.width == 1
        and not any(
            (
                dxf.flags,
                dxf.rotation,
                dxf.oblique,
                dxf.halign,
                dxf.valign,
                dxf.text_generation_flag,
                dxf.invisible,
            )
        )
        and dxf.extrusion == (0, 0, 1)
        and not entity.has_embedded_mtext_entity
    )


def _qualify(doc, preview: Preview, rules: RuleConfig) -> list[FieldChange]:
    if preview.problems or not preview.destination or not preview.template:
        raise ValueError("Blocked preview. " + " ".join(preview.problems))
    if preview.kind != "attributes" or preview.block != "ISSUE_BOX":
        raise ValueError("Only ISSUE_BOX attributes can be issued. Keep the reviewed JSON.")
    selection = preview.selection
    if doc.dxfversion < "AC1021" or doc.units != 4:
        raise ValueError("Use an R2007 or newer UTF-8 text DXF in millimetres.")
    layout = doc.layout(selection.layout)
    ref = doc.entitydb[selection.target]
    block = doc.blocks.get(preview.block)
    if (
        not layout.is_any_paperspace
        or ref.dxf.owner != layout.block_record_handle
        or ref.dxf.name != preview.block
        or ref.mcount != 1
        or ref.dxf.rotation != 0
        or ref.dxf.extrusion != (0, 0, 1)
        or ref.dxf.invisible
        or any(scale != 1 for scale in (ref.dxf.xscale, ref.dxf.yscale, ref.dxf.zscale))
        or block.block.dxf.flags & ~2
        or block.block.dxf.xref_path
        or block.base_point != (0, 0, 0)
        or "|" in block.name
    ):
        raise ValueError("Choose one ordinary unscaled paper-space ISSUE_BOX instance.")
    if block.name.upper() in {name.upper() for name in rules.protected_blocks}:
        raise ValueError(f"Protected block {block.name}")
    protected = {
        name.upper()
        for name in (
            *RuleConfig().protected_layers,
            *settings.protected_layers,
            *rules.protected_layers,
        )
    }
    for entity in (ref, block.block, block.block_record):
        _ordinary(entity)
    for entity in (ref, block.block):
        _check_layer(doc, entity, protected)
    style = doc.styles.get("Standard").dxf
    if (
        style.font.lower() not in {"txt", "txt.shx"}
        or style.bigfont
        or style.width != 1
        or style.oblique
        or style.generation_flags
        or style.height
    ):
        raise ValueError("The title-block text style differs from the qualified template.")

    definitions = [e for e in block if e.dxftype() == "ATTDEF"]
    expected = {f"{tag}_{i}" for tag, _, _ in _COLUMNS for i in range(1, 4)}
    for fields in (definitions, ref.attribs):
        if len(fields) != len(expected) or {e.dxf.tag for e in fields} != expected:
            raise ValueError("Expected three unique numbered ISSUE_BOX attribute rows.")
    if len(preview.current) != 3:
        raise ValueError("Map all three rows in order.")
    for number, row in enumerate(preview.current, 1):
        for cell, (tag, x, _) in zip(row, _COLUMNS, strict=True):
            key = f"{tag}_{number}"
            if cell.key != key:
                raise ValueError("Use ISSUE_BOX tags in ascending issue order.")
            definition = block.get_attdef(key)
            attribute = ref.get_attrib(key)
            if attribute.dxf.handle != cell.handle or attribute.dxf.owner != ref.dxf.handle:
                raise ValueError(f"Unexpected attribute identity for {key}.")
            point = (x, 28 - 7 * number, 0)
            for entity, position in ((definition, point), (attribute, ref.dxf.insert + point)):
                _ordinary(entity)
                _check_layer(doc, entity, protected)
                if not _plain_cell(entity, position):
                    raise ValueError(f"Check the placement or formatting of {key}.")
    changes = []
    for field, cell, (_, _, limit) in zip(
        FIELDS, preview.current[preview.destination - 1], _COLUMNS, strict=True
    ):
        value = getattr(selection.entry, field)
        if cell.text != "":
            raise ValueError(f"{cell.key} must be exactly blank.")
        if not value.isascii() or "^" in value or len(value) > limit:
            raise ValueError(
                f"Use plain ASCII without caret codes, at most {limit} characters for {field}."
            )
        changes.append(FieldChange(tag=cell.key, handle=cell.handle, before="", after=value))
    return changes


def _patch(source: Path, stream: BinaryIO, target: str, changes: list[FieldChange]) -> str:
    """Copy raw tag pairs, substituting only the four blank group-1 values.

    A full DXF serialization can rewrite unrelated handles, timestamps and
    presentation data. Check the original INSERT sequence as well as ezdxf's
    resolved handles, since a reader can repair duplicate handles on load.
    """
    fields = {c.handle: c for c in changes}
    found: set[str] = set()
    digest = hashlib.sha256()
    kind = handle = parent = ""
    seen_target = False
    with source.open("rb") as original:
        for code_line in original:
            raw = original.readline()
            if not raw.endswith(b"\n") or not code_line.strip().isdigit():
                raise ValueError("Expected complete text DXF tag pairs.")
            code = int(code_line)
            value = raw.removesuffix(b"\n").removesuffix(b"\r").decode("utf-8")
            if code == 0:
                if value != "ATTRIB":
                    parent = ""
                kind, handle = value, ""
            elif code == 5:
                handle = value.strip().upper()
                if handle == target:
                    if seen_target or kind != "INSERT":
                        raise ValueError("Ambiguous raw INSERT handle.")
                    seen_target = True
                    parent = target
                if handle in fields and (kind != "ATTRIB" or parent != target or handle in found):
                    raise ValueError("Ambiguous raw attribute ownership.")
            elif handle in fields and code == 1:
                if value or handle in found:
                    raise ValueError("Expected one empty native text value per field.")
                raw = fields[handle].after.encode("ascii") + raw
                found.add(handle)
            elif handle in fields and code == 2 and value != fields[handle].tag:
                raise ValueError("Native attribute tag differs from the approved row.")
            stream.write(code_line)
            stream.write(raw)
            digest.update(code_line)
            digest.update(raw)
    if len(found) != 4:
        raise ValueError("Could not locate four unique native attribute values.")
    return digest.hexdigest()


def _readback(doc, path: Path, preview: Preview, changes: list[FieldChange], digest: str) -> int:
    if drawing_digest(path) != digest:
        raise ValueError("The staged DXF differs from the approved bytes.")
    reopened = ezdxf.readfile(path)
    after = reopened.entitydb[preview.selection.target]
    if not isinstance(after, Insert):
        raise ValueError("The issued title block is missing.")
    expected = {c.handle: c.after for c in changes}
    for row in preview.current:
        for cell in row:
            attr = after.get_attrib(cell.key)
            if (
                attr is None
                or attr.dxf.handle != cell.handle
                or attr.dxf.text != expected.get(cell.handle, cell.text)
            ):
                raise ValueError(f"Native readback failed for {cell.key}.")
    before = inspect_dimensions(doc, preview.source_sha256)
    checked = inspect_dimensions(reopened, digest)
    if before.model_copy(update={"source_sha256": digest}) != checked:
        raise ValueError("Dimension evidence changed during issue.")
    return len(checked.dimensions)


def _compare(directory: Path, candidate: Path) -> None:
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Choose a new issue directory or an exact existing delivery.")
    for name in _FILES:
        other = directory / name
        if (
            other.is_symlink()
            or not other.is_file()
            or other.stat().st_size != (candidate / name).stat().st_size
            or drawing_digest(other) != drawing_digest(candidate / name)
        ):
            raise ValueError(f"Existing delivery differs at {name}. Nothing was replaced.")


@operation
def issue_revision(
    source: Path,
    saved: bytes,
    approval: RowApproval,
    output: Path,
    *,
    rules: RuleConfig | None = None,
    verify_only: bool = False,
) -> IssueReceipt:
    """Stage a complete issue and publish in one rename, or compare on a retry."""
    if len(saved) > MAX_EVIDENCE or hashlib.sha256(saved).hexdigest() != approval.preview_sha256:
        raise ReviewError("changed", "Approval does not match this preview file.")
    check_files(source, limit=MAX_SOURCE)
    check_save_path(output, source)
    if not verify_only:
        output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=None if verify_only else output.parent) as temp:
        # Bind every read, including the raw tag pass, to the same snapshot.
        snapshot = Path(temp) / "source.dxf"
        shutil.copyfile(source, snapshot)
        preview = replay_table(snapshot, parse_evidence_json(saved, "preview.json"))
        doc = ezdxf.readfile(snapshot)
        changes = _qualify(doc, preview, rules or RuleConfig())
        assert preview.template and preview.block and preview.destination
        staging = Path(temp) / "delivery"
        staging.mkdir()
        native = staging / "issued.dxf"
        with native.open("xb") as stream:
            digest = _patch(snapshot, stream, preview.selection.target, changes)
        count = _readback(doc, native, preview, changes, digest)
        receipt = IssueReceipt(
            approval=approval,
            source_sha256=preview.source_sha256,
            output_sha256=digest,
            template_identity=preview.template.identity,
            layout=preview.selection.layout,
            target=preview.selection.target,
            block=preview.block,
            row=preview.destination,
            changes=changes,
            dimensions_checked=count,
        )
        (staging / "preview.json").write_bytes(saved)
        (staging / "receipt.json").write_text(
            receipt.model_dump_json(indent=2), encoding="utf-8", newline="\n"
        )
        if drawing_digest(source) != preview.source_sha256:
            raise ReviewError("changed", "Source changed during approval.")
        if not verify_only and not os.path.lexists(output):
            try:
                staging.rename(output)
                return receipt
            except OSError:
                if not os.path.lexists(output):
                    raise
        _compare(output, staging)
        return receipt


def verify_issue(source: Path, directory: Path, *, rules: RuleConfig | None = None) -> IssueReceipt:
    """Reproduce a delivery from the original and the supplied review record."""
    preview = directory / "preview.json"
    receipt = directory / "receipt.json"
    if directory.is_symlink() or preview.is_symlink() or receipt.is_symlink():
        raise ValueError("Choose the original issue directory.")
    check_files(receipt, preview)
    record = IssueReceipt.model_validate_json(receipt.read_bytes())
    return issue_revision(
        source, preview.read_bytes(), record.approval, directory, rules=rules, verify_only=True
    )
