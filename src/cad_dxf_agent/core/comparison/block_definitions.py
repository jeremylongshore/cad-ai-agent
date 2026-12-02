"""Collect the native block resources needed by reviewed revision block instances."""

from __future__ import annotations

import hashlib
import math
from io import StringIO

import ezdxf
from ezdxf import xref
from ezdxf.document import Drawing
from ezdxf.entities import Insert
from ezdxf.lldxf.tagwriter import TagWriter
from ezdxf.math import Matrix44

from ...models.cad_schema import EntityType
from ...models.comparison_schema import ChangeCategory, ComparisonResult, GeometrySnapshot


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


def _scale_geometry(package: Drawing, scale: float) -> bool:
    """Express simple native block geometry in common units for comparison."""
    matrix = Matrix44.scale(scale)
    for layout in package.blocks:
        if layout.is_any_layout:
            continue
        assert layout.block is not None
        layout.block.dxf.base_point *= scale
        for entity in layout:
            if isinstance(entity, Insert):
                if entity.attribs:
                    return False
                entity.dxf.insert *= scale
                for key in ("row_spacing", "column_spacing"):
                    if entity.dxf.hasattr(key):
                        setattr(entity.dxf, key, getattr(entity.dxf, key) * scale)
            elif entity.dxftype() in {
                "LINE",
                "ARC",
                "CIRCLE",
                "ELLIPSE",
                "LWPOLYLINE",
                "POINT",
                "SOLID",
                "3DFACE",
            }:
                entity.transform(matrix)
            else:
                # A native import can preserve richer entities such as dimensions.
                # Request review when their physical equivalence is uncertain.
                return False
    return True


def _name_hash(name: str) -> str:
    return hashlib.sha256(name.casefold().encode()).hexdigest()


def _origin(doc: Drawing, name: str) -> tuple[str, str, str]:
    # The DXF metadata value limit is 254 characters, including for long symbol names.
    value = doc.ezdxf_metadata().get("CAD_REVISION_" + _name_hash(name), "")
    parts = value.split(":")
    if len(parts) == 3 and all(len(part) == 64 for part in parts):
        return parts[0], parts[1], parts[2]
    return _name_hash(name), "", ""


def _source_fingerprint(doc: Drawing, name: str, package: Drawing) -> str:
    _, original, installed = _origin(doc, name)
    actual = _signature(package).hex()
    return original if actual == installed else actual


def remember_import(
    source: Drawing, root: str, source_name: str, target: Drawing, alias: str
) -> None:
    identity, _, installed_before = _origin(source, root)
    if not installed_before:
        identity = _name_hash(source_name)
        if alias.casefold() == source_name.casefold():
            return
    original = _source_fingerprint(source, root, _package(source, root))
    installed = _signature(_package(target, alias)).hex()
    target.ezdxf_metadata()["CAD_REVISION_" + _name_hash(alias)] = ":".join(
        (identity, original, installed)
    )


def identify_block_families(doc: Drawing, snapshots: list[GeometrySnapshot]) -> None:
    """Give matching a common name for source blocks and previously imported aliases."""
    names: dict[str, str] = {}
    for snap in snapshots:
        if snap.block_name:
            if snap.block_name not in names:
                names[snap.block_name] = _origin(doc, snap.block_name)[0]
            snap.attributes["block_family_id"] = names[snap.block_name]


def _physical_scales_match(before: GeometrySnapshot, after: GeometrySnapshot, scale: float) -> bool:
    return all(
        math.isclose(before.attributes.get(key, 1), after.attributes.get(key, 1) * scale)
        for key in ("insert_xscale", "insert_yscale", "insert_zscale")
    )


def _definition_record(
    master: Drawing,
    revision: Drawing,
    name: str,
    scale: float,
    master_name: str,
    equal_instance_scales: bool,
) -> dict | None:
    source = _package(revision, name)
    existing = master_name in master.blocks
    if existing:
        try:
            original = _package(master, master_name)
        except (ezdxf.DXFError, ValueError):
            original = None
        if original is not None:
            if equal_instance_scales and _source_fingerprint(
                master, master_name, original
            ) == _source_fingerprint(revision, name, source):
                return None
            if scale == 1:
                if _signature(original) == _signature(source):
                    return None
            else:
                if (
                    _scale_geometry(original, 1)
                    and _scale_geometry(source, scale)
                    and _signature(original) == _signature(source)
                ):
                    return None
                source = _package(revision, name)
    if revision.dxfversion > master.dxfversion:
        return {
            "error": (
                f"Importing block {name} requires a master saved in the revision DXF "
                "version or newer"
            ),
            "requires_import": True,
        }
    root = source.modelspace()[0].dxf.name
    lineage = _origin(revision, name)
    if lineage[2]:
        source.ezdxf_metadata()["CAD_REVISION_" + _name_hash(root)] = ":".join(lineage)
    stream = StringIO()
    source.write(stream)
    return {
        "drawing": stream.getvalue(),
        "root": root,
        "source_name": name,
        "scale": scale,
        "decision": "separate" if existing else "import",
    }


def prepare_block_changes(
    result: ComparisonResult,
    master: Drawing,
    revision: Drawing,
    scale: float,
    warnings: list[str],
) -> None:
    records: dict[tuple[str, str, bool], dict | None] = {}
    for change in result.changes:
        snap = change.revision_snapshot
        if not snap or snap.entity_type != EntityType.INSERT or not snap.block_name:
            continue
        name = snap.block_name
        previous = change.master_snapshot
        master_name = previous.block_name if previous else name
        if not master_name:
            continue
        aliased = master_name != name
        if previous and previous.matching_block_name != snap.matching_block_name:
            continue
        equal_scales = bool(
            previous and (aliased or scale != 1) and _physical_scales_match(previous, snap, scale)
        )
        key = (master_name, name, equal_scales)
        if key not in records:
            try:
                records[key] = _definition_record(
                    master, revision, name, scale, master_name, equal_scales
                )
            except (ezdxf.DXFError, ValueError) as exc:
                records[key] = {"error": str(exc)}
            new_record = records[key]
            if new_record:
                note = block_review_note(name, new_record)
                if note not in warnings:
                    warnings.append(note)
        record = records[key]
        if previous and record and "error" in record and not record.get("requires_import"):
            # External references may have no local geometry to compare.
            continue
        initial = change.category
        if record:
            snap.attributes["block_definition"] = record
            if previous:
                change.category = ChangeCategory.MODIFIED
                change.modifications = {**(change.modifications or {}), "block_definition": name}
        if initial != change.category:
            result.summary[initial.value] -= 1
            result.summary[change.category.value] += 1


def block_review_note(name: str, record: dict) -> str:
    if "error" in record:
        return f"Cannot import {name}: {record['error']}"
    if record["decision"] == "separate":
        return f"Use a separate revision definition for {name}; preserve other master instances"
    return f"Import revision block definition {name}"
