"""Private edit labels and native DXF checks for the offline evaluation corpus."""

from __future__ import annotations

import math
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Literal, NamedTuple, Self

import ezdxf
from ezdxf.lldxf.tagwriter import TagCollector
from pydantic import ConfigDict, JsonValue, model_validator
from scripts.check_revision_corpus import Digest, Record, digest

from cad_dxf_agent.models.config_schema import RuleConfig
from cad_dxf_agent.models.ops_schema import ChangeSet, EditOperation, OpType
from cad_dxf_agent.models.response_schema import TaskFamily


class Operation(EditOperation):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    params: dict[str, JsonValue]

    @model_validator(mode="after")
    def valid_layer(self) -> Self:
        layer = self.params.get("layer")
        if layer is not None and not isinstance(layer, str):
            raise ValueError("A layer must be a name.")
        return self


class Rubric(Record):
    version: Literal[1]
    route: TaskFamily
    decision: Literal["apply", "refuse", "clarify"]
    operations: list[Operation]
    blocked: list[OpType]
    reference_sha256: Digest | None = None

    @model_validator(mode="after")
    def check_decision(self) -> Self:
        apply = self.decision == "apply"
        if apply != bool(self.operations) or apply != bool(self.reference_sha256):
            raise ValueError("Only applied edits require operations and a reference DXF.")
        if len(set(self.blocked)) != len(self.blocked) or any(
            op.op_type in self.blocked for op in self.operations
        ):
            raise ValueError("Contradictory blocked operation list.")
        return self


class Entity(NamedTuple):
    layout: str | None
    kind: str
    layer: str
    tags: tuple


class Snapshot(NamedTuple):
    unit: str | None
    protected: set[str]
    tables: dict
    entities: dict[str, Entity]


def tags(entity, version: str) -> tuple:
    # Includes linked VERTEX/ATTRIB records and extended data.
    data = tuple(TagCollector.dxftags(entity, dxfversion=version))
    if any(isinstance(t.value, float) and not math.isfinite(t.value) for t in data):
        raise ValueError("Nonfinite native geometry.")
    return data


def snapshot(path: Path, expected: str) -> Snapshot:
    if digest(path) != expected:
        raise ValueError("DXF digest mismatch.")
    drawing = ezdxf.readfile(path)
    version = drawing.dxfversion
    protected = {name.upper() for name in RuleConfig().protected_layers}
    protected.update(layer.dxf.name.upper() for layer in drawing.layers if layer.is_locked())
    spaces = {layout.block_record_handle: layout.name for layout in drawing.layouts}
    tables: dict = {"layouts": spaces, "version": version, "units": drawing.units}
    for table in (drawing.layers, drawing.styles, drawing.linetypes, drawing.dimstyles):
        for item in table:
            tables[item.dxftype(), item.dxf.handle] = tags(item, version)
    entities = {}
    for block in drawing.blocks:
        owner = block.block_record_handle
        tables["block", owner] = tags(block.block, version), tags(block.block_record, version)
        for entity in block:
            handle = entity.dxf.handle
            if not handle or handle in entities:
                raise ValueError("Ambiguous native handle.")
            entities[handle] = Entity(
                spaces.get(owner), entity.dxftype(), entity.dxf.layer, tags(entity, version)
            )
    if digest(path) != expected:
        raise ValueError("DXF changed while reopening.")
    return Snapshot(ezdxf.units.decode(drawing.units), protected, tables, entities)


def check_reference(path: Path, source: Snapshot, reference: Snapshot, rubric: Rubric) -> None:
    """The reviewer may change only the declared targets on editable layers."""
    from cad_dxf_agent.core.dxf_reader import load_dxf
    from cad_dxf_agent.core.validators import validate_changeset

    plan = ChangeSet(operations=list(rubric.operations))
    if not validate_changeset(plan, load_dxf(path), RuleConfig()).valid:
        raise ValueError("The reference plan is blocked by the native validator.")
    modified, deleted = set(), set()
    additions: Counter = Counter()
    for op in rubric.operations:
        handle = op.target_handle
        if op.creation_layer is not None:
            if handle or op.creation_layer.upper() in source.protected:
                raise ValueError("Invalid creation target.")
            kind = {"add_block": "INSERT", "add_polyline": "LWPOLYLINE"}.get(
                op.op_type, op.op_type.removeprefix("add_").upper()
            )
            additions[op.target_space, kind, op.creation_layer] += 1
            continue
        if handle is None:
            raise ValueError("Missing target handle.")
        item = source.entities.get(handle)
        if (
            not item
            or item.layout != op.target_space
            or item.layer.upper() in source.protected
            or (op.target_layer is not None and item.layer != op.target_layer)
            or handle in deleted
        ):
            raise ValueError("Invalid or protected source handle.")
        if op.op_type == OpType.COPY_ENTITY:
            additions[item.layout, item.kind, item.layer] += 1
        elif op.op_type == OpType.DELETE_ENTITY:
            deleted.add(handle)
            modified.discard(handle)
        else:
            modified.add(handle)
    before, after = source.entities, reference.entities
    actual_added = Counter(after[h][:3] for h in after.keys() - before.keys())
    if (
        source.tables != reference.tables
        or before.keys() - after.keys() != deleted
        or additions != actual_added
        or any(layout is None for layout, _, _ in actual_added)
    ):
        raise ValueError("Reference changed unexpected drawing content.")
    for handle in before.keys() & after.keys():
        old, new = before[handle], after[handle]
        if old[:3] != new[:3] or (old != new) != (handle in modified):
            raise ValueError("Reference target set differs from the plan.")


def matches(source: Snapshot, reference: Snapshot, delivered: Snapshot, tolerance: float) -> bool:
    """Unchanged tags stay exact. Only edited coordinates receive linear tolerance."""
    if delivered.tables != source.tables or reference.entities.keys() != delivered.entities.keys():
        return False
    bound = Decimal(str(tolerance))
    for handle, gold in reference.entities.items():
        original = source.entities.get(handle)
        actual = delivered.entities[handle]
        if actual == gold:
            continue
        if original == gold or actual == original or gold[:3] != actual[:3]:
            return False
        if len(gold.tags) != len(actual.tags):
            return False
        for i, (wanted, found) in enumerate(zip(gold.tags, actual.tags, strict=True)):
            if wanted == found:
                continue
            if (
                wanted.code != found.code
                or not 10 <= wanted.code <= 39
                or (original and i < len(original.tags) and original.tags[i] == wanted)
                or abs(Decimal(str(wanted.value)) - Decimal(str(found.value))) > bound
            ):
                return False
    return True
