"""Collect the native block resources needed by approved revision additions."""

from __future__ import annotations

import hashlib
from io import StringIO

import ezdxf
from ezdxf import xref
from ezdxf.document import Drawing
from ezdxf.entities import Insert
from ezdxf.lldxf.tagwriter import TagWriter

from ...models.cad_schema import EntityType
from ...models.comparison_schema import ChangeCategory, EntityChange


def _package(doc: Drawing, name: str) -> Drawing:
    """Copy the definition and its dependencies into a standalone DXF."""
    pending = [(name, False)]
    active: set[str] = set()
    seen: set[str] = set()
    while pending:
        current, finished = pending.pop()
        key = current.casefold()
        if finished:
            active.remove(key)
            seen.add(key)
            continue
        if key in seen:
            continue
        if key in active:
            raise ValueError(f"Recursive block definition: {current}")
        if current not in doc.blocks:
            raise ValueError(f"Block definition not found: {current}")
        layout = doc.blocks.get(current)
        header = layout.block
        if header is None or layout.is_any_layout:
            raise ValueError(f"Invalid block definition: {current}")
        if header.is_xref or header.is_xref_overlay:
            raise ValueError(f"External block must be bound before delivery: {current}")
        active.add(key)
        pending.append((current, True))
        pending.extend((entity.dxf.name, False) for entity in layout if isinstance(entity, Insert))

    # Import a marker along with its dependencies. Its mapped name also works for
    # anonymous blocks, which DXF renumbers when crossing document boundaries.
    package = ezdxf.new(doc.dxfversion)
    layout_space = doc.modelspace()
    marker = layout_space.add_blockref(name, (0, 0))
    try:
        loader = xref.Loader(doc, package, conflict_policy=xref.ConflictPolicy.NUM_PREFIX)
        loader.add_command(xref.LoadEntities([marker], package.modelspace()))
        loader.execute()
    finally:
        layout_space.delete_entity(marker)
    copied = list(package.modelspace())
    if len(copied) != 1 or not isinstance(copied[0], Insert):
        raise ValueError(f"Could not package block {name}")
    _verify_copy(doc, name, package, copied[0].dxf.name)
    return package


def _verify_copy(source: Drawing, root: str, target: Drawing, mapped: str) -> None:
    """Reject imports when the DXF library skipped entities in a reachable definition."""
    pending = [(root, mapped)]
    seen = set()
    while pending:
        pair = pending.pop()
        if pair in seen:
            continue
        seen.add(pair)
        original, imported = pair
        if imported not in target.blocks:
            raise ValueError(f"Missing copied block definition: {original}")
        before, after = source.blocks.get(original), target.blocks.get(imported)
        if len(before) != len(after):
            raise ValueError(f"Incomplete copy of block definition: {original}")
        for old, new in zip(before, after, strict=True):
            if old.dxftype() != new.dxftype():
                raise ValueError(f"Incompatible copied entity in block: {original}")
            if isinstance(old, Insert) and isinstance(new, Insert):
                pending.append((old.dxf.name, new.dxf.name))


def _signature(package: Drawing) -> bytes:
    # Both packages are freshly generated. Compare the native entities, tables
    # and objects, excluding generated header IDs and library timestamps.
    metadata = package.ezdxf_metadata()
    for key in ("CREATED_BY_EZDXF", "WRITTEN_BY_EZDXF"):
        metadata[key] = "revision comparison"
    stream = StringIO()
    writer = TagWriter(stream, dxfversion=package.dxfversion)
    package.classes.export_dxf(writer)
    package.tables.export_dxf(writer)
    package.blocks.export_dxf(writer)
    package.objects.export_dxf(writer)
    package.acdsdata.export_dxf(writer)
    return hashlib.sha256(stream.getvalue().encode()).digest()


def _definition_record(master: Drawing, revision: Drawing, name: str, scale: float) -> dict | None:
    source = _package(revision, name)
    existing = name in master.blocks
    if existing and scale == 1:
        try:
            original = _package(master, name)
        except (ezdxf.DXFError, ValueError):
            original = None
        if original is not None and _signature(original) == _signature(source):
            return None
    if revision.dxfversion > master.dxfversion:
        raise ValueError(
            f"Importing block {name} requires a master saved in the revision DXF version or newer"
        )
    stream = StringIO()
    source.write(stream)
    return {
        "drawing": stream.getvalue(),
        "root": source.modelspace()[0].dxf.name,
        "scale": scale,
        "decision": "separate" if existing else "import",
    }


def prepare_block_additions(
    changes: list[EntityChange],
    master: Drawing,
    revision: Drawing,
    scale: float,
    warnings: list[str],
) -> None:
    records: dict[str, dict | None] = {}
    for change in changes:
        snap = change.revision_snapshot
        if (
            change.category != ChangeCategory.ADDED
            or not snap
            or snap.entity_type != EntityType.INSERT
        ):
            continue
        name = snap.block_name
        if not name:
            continue
        if name not in records:
            try:
                records[name] = _definition_record(master, revision, name, scale)
            except (ezdxf.DXFError, ValueError) as exc:
                records[name] = {"error": str(exc)}
            record = records[name]
            if record:
                warnings.append(block_review_note(name, record))
        if records[name]:
            snap.attributes["block_definition"] = records[name]


def block_review_note(name: str, record: dict) -> str:
    if "error" in record:
        return f"Cannot import {name}: {record['error']}"
    if record["decision"] == "separate":
        return f"Use a separate revision definition for {name}; preserve existing master instances"
    return f"Import revision block definition {name}"
