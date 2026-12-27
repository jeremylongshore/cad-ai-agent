"""Approve one native title-block row, retaining the rest of the DXF byte for byte."""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

import ezdxf
from ezdxf.entities import Insert, MText, Text

from ..models.config_schema import RuleConfig
from ..models.revision_table import (
    FIELDS,
    FieldChange,
    IssueReceipt,
    Preview,
    RowApproval,
    SetPreview,
    SetReceipt,
)
from ..settings import settings
from .dimensions import inspect_dimensions
from .issue_frame import check_frame, qualify_frame, write_frame
from .pdf_measure import parse_evidence_json
from .plan_converter import drawing_digest
from .review import MAX_EVIDENCE, MAX_SOURCE, ReviewError, check_files, operation
from .revision_grid import HEADERS, cell_text, grid_entities
from .revision_table import replay_table
from .revision_visibility import entity_plot_problem
from .save_as import check_save_path
from .xref_delivery import package_working_set
from .xref_files import MAX_TOTAL
from .xref_graph import XrefRequest, resolve_xrefs

# Both templates use four 2 mm fields. Limit text to leave room for letter bearings.
_BLOCK_X = (0, 20, 57, 145)
_LIMITS = (6, 10, 28, 6)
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
    if problem := entity_plot_problem(entity):
        raise ValueError(problem)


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


def _qualify_block(doc, preview: Preview, rules: RuleConfig, protected: set[str]) -> None:
    if preview.kind != "attributes" or preview.block != "ISSUE_BOX":
        raise ValueError("Choose a qualified ISSUE_BOX or paper-space text grid.")
    selection = preview.selection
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
    for entity in (ref, block.block, block.block_record):
        _ordinary(entity)
    for entity in (ref, block.block):
        _check_layer(doc, entity, protected)
    definitions = [e for e in block if e.dxftype() == "ATTDEF"]
    expected = {f"{tag}_{i}" for tag in HEADERS for i in range(1, 4)}
    for fields in (definitions, ref.attribs):
        if len(fields) != len(expected) or {e.dxf.tag for e in fields} != expected:
            raise ValueError("Expected three unique numbered ISSUE_BOX attribute rows.")
    if len(preview.current) != 3:
        raise ValueError("Map all three rows in order.")
    for number, row in enumerate(preview.current, 1):
        for cell, tag, x in zip(row, HEADERS, _BLOCK_X, strict=True):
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


def _protected(rules: RuleConfig) -> set[str]:
    return {
        name.upper()
        for name in (
            *RuleConfig().protected_layers,
            *settings.protected_layers,
            *rules.protected_layers,
        )
    }


def _qualify(doc, preview: Preview, rules: RuleConfig, source: Path) -> list[FieldChange]:
    if preview.problems or not preview.destination or not preview.template:
        raise ValueError("Blocked preview. " + " ".join(preview.problems))
    selection = preview.selection
    if doc.dxfversion < "AC1021" or doc.units != 4:
        raise ValueError("Use an R2007 or newer UTF-8 text DXF in millimetres.")
    protected = _protected(rules)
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

    if preview.kind == "text":
        for entity in grid_entities(doc.layout(selection.layout), preview, source):
            _ordinary(entity)
            _check_layer(doc, entity, protected)
    else:
        _qualify_block(doc, preview, rules, protected)
    if preview.kind == "text" and any(
        len(cell.text) > limit
        for row in preview.current
        for cell, limit in zip(row, _LIMITS, strict=True)
    ):
        raise ValueError("Existing grid text exceeds the qualified field limits.")
    changes = []
    for field, cell, header, limit in zip(
        FIELDS, preview.current[preview.destination - 1], HEADERS, _LIMITS, strict=True
    ):
        value = getattr(selection.entry, field)
        if cell.text != "":
            raise ValueError(f"{cell.key} must be exactly blank.")
        if not value.isascii() or "^" in value or len(value) > limit:
            raise ValueError(
                f"Use plain ASCII without caret codes, at most {limit} characters for {field}."
            )
        tag = header if preview.kind == "text" else cell.key
        changes.append(FieldChange(tag=tag, handle=cell.handle, before="", after=value))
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
                if target != "text" and handle == target:
                    if seen_target or kind != "INSERT":
                        raise ValueError("Ambiguous raw INSERT handle.")
                    seen_target = True
                    parent = target
                if handle in fields:
                    if target == "text":
                        expected_kind = "MTEXT" if fields[handle].tag == "DESC" else "TEXT"
                        if handle in found or kind != expected_kind:
                            raise ValueError("Ambiguous raw grid ownership.")
                    elif kind != "ATTRIB" or parent != target or handle in found:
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
        raise ValueError("Could not locate four unique native text values.")
    return digest.hexdigest()


def _readback(doc, path: Path, preview: Preview, changes: list[FieldChange], digest: str) -> int:
    if drawing_digest(path) != digest:
        raise ValueError("The staged DXF differs from the approved bytes.")
    reopened = ezdxf.readfile(path)
    after: Insert | None = None
    if preview.kind == "attributes":
        ref = reopened.entitydb[preview.selection.target]
        if not isinstance(ref, Insert):
            raise ValueError("The issued title block is missing.")
        after = ref
    elif preview.kind == "framed":
        check_frame(reopened, preview, changes)
    else:
        grid_entities(reopened.layout(preview.selection.layout), preview, path)
    expected = {c.handle: c.after for c in changes}
    for row in preview.current:
        for cell in row:
            if preview.kind == "framed" and not cell.handle:
                continue
            entity = after.get_attrib(cell.key) if after else reopened.entitydb.get(cell.handle)
            if (
                not isinstance(entity, (Text, MText))
                or entity.dxf.handle != cell.handle
                or entity.dxftype() != cell.entity
                or cell_text(entity) != expected.get(cell.handle, cell.text)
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
    if (candidate / "issued-set.zip").exists():
        names: tuple[str, ...] = (*_FILES, "issued-set.zip")
    else:
        names = _FILES
        if os.path.lexists(directory / "issued-set.zip"):
            raise ValueError("Unexpected drawing set in standalone issue.")
    for name in names:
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
    drawing_set: Path | None = None,
) -> IssueReceipt:
    """Stage a complete issue and publish in one rename, or compare on a retry."""
    if len(saved) > MAX_EVIDENCE or hashlib.sha256(saved).hexdigest() != approval.preview_sha256:
        raise ReviewError("changed", "Approval does not match this preview file.")
    check_files(source, limit=MAX_SOURCE)
    check_save_path(output, source, drawing_set)
    if not verify_only:
        output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=None if verify_only else output.parent) as temp:
        # Bind every read, including the raw tag pass, to the same snapshot.
        snapshot = Path(temp) / "source.dxf"
        shutil.copyfile(source, snapshot)
        archive = None
        if drawing_set is not None:
            check_files(drawing_set, limit=MAX_TOTAL)
            archive = Path(temp) / "source-set.zip"
            shutil.copyfile(drawing_set, archive)
        preview = replay_table(
            snapshot, parse_evidence_json(saved, "preview.json"), drawing_set=archive
        )
        doc = ezdxf.readfile(snapshot)
        rules = rules or RuleConfig()
        staging = Path(temp) / "delivery"
        staging.mkdir()
        native = staging / "issued.dxf"
        with native.open("xb") as stream:
            if preview.kind == "framed":
                plan = qualify_frame(doc, preview, snapshot, _protected(rules))
                changes, digest = write_frame(doc, snapshot, stream, preview, plan)
            else:
                changes = _qualify(doc, preview, rules, snapshot)
                digest = _patch(snapshot, stream, preview.selection.target, changes)
        assert preview.template and preview.destination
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
        if isinstance(preview, SetPreview):
            assert archive is not None and drawing_set is not None
            binding = preview.drawing_set
            issued = staging / "issued-set.zip"
            report = package_working_set(archive, native, issued)
            # The row patch cannot add, remove or replace any reference.
            if (
                report.host != binding.host
                or {d.path: d.sha256 for d in report.drawings}
                != {**binding.drawings, binding.host: digest}
                or report.resolved != binding.resolved
                or report.excluded_overlays != binding.excluded_overlays
                or drawing_digest(drawing_set) != binding.sha256
            ):
                raise ReviewError("changed", "Drawing set changed during approval.")
            if verify_only:
                # Compression and ZIP platform fields can differ on the recipient's OS.
                # Reopen the actual archive and compare its complete placement graph
                # with the regenerated graph, then check its exact recorded digest.
                delivered = output / "issued-set.zip"
                if delivered.is_symlink():
                    raise ValueError("Choose the original issued drawing set.")
                check_files(delivered, limit=MAX_TOTAL)
                shutil.copyfile(delivered, issued)
                if resolve_xrefs(XrefRequest(host="", archive=issued)) != report:
                    raise ReviewError(
                        "changed", "Issued drawing set differs from the approved set."
                    )
            receipt = SetReceipt(
                **receipt.model_dump(),
                source_set_sha256=binding.sha256,
                issued_set_sha256=drawing_digest(issued),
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


def verify_issue(
    source: Path,
    directory: Path,
    *,
    rules: RuleConfig | None = None,
    drawing_set: Path | None = None,
) -> IssueReceipt:
    """Reproduce a delivery from the original and the supplied review record."""
    preview = directory / "preview.json"
    receipt = directory / "receipt.json"
    if directory.is_symlink() or preview.is_symlink() or receipt.is_symlink():
        raise ValueError("Choose the original issue directory.")
    check_files(receipt, preview)
    raw = parse_evidence_json(receipt.read_bytes(), receipt.name)
    if isinstance(raw, dict) and "source_set_sha256" in raw and drawing_set is None:
        raise ReviewError(
            "drawing_set", "Supply the original --drawing-set ZIP to verify this issue."
        )
    record = (SetReceipt if drawing_set is not None else IssueReceipt).model_validate(raw)
    return issue_revision(
        source,
        preview.read_bytes(),
        record.approval,
        directory,
        rules=rules,
        verify_only=True,
        drawing_set=drawing_set,
    )
