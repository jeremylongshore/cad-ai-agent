"""Verify reviewed annotation base heights on the bytes staged for delivery."""

from __future__ import annotations

import math
from pathlib import Path

import ezdxf

from ...models.comparison_schema import ApplyResult, RevisionOp, RevisionOpType


def verify_text_heights(path: Path, ops: list[RevisionOp], applied: ApplyResult) -> dict | None:
    by_id = {op.op_id: op for op in ops}
    checks = {}
    for attempt in applied.applied:
        if not attempt.success or attempt.op_type != RevisionOpType.MODIFY_ATTRIBUTES:
            continue
        op = by_id[attempt.op_id]
        for field, kind in (("height", "TEXT"), ("char_height", "MTEXT")):
            if op.forward.keys() == {field} and op.reverse.keys() == {field}:
                checks[op.target_handle, field] = {
                    "op_id": op.op_id,
                    "handle": op.target_handle,
                    "entity_type": kind,
                    "field": field,
                    "expected": op.forward[field],
                }
    if not checks:
        return None
    rows = list(checks.values())
    try:
        saved = ezdxf.readfile(path)
    except (OSError, ezdxf.DXFError, UnicodeError) as exc:
        return {"status": "failed", "checks": rows, "error": f"Cannot reopen staged DXF: {exc}"}
    errors = []
    owner = saved.modelspace().layout_key
    for row in rows:
        entity = saved.entitydb.get(row["handle"])
        actual = None
        if (
            entity is not None
            and entity.dxftype() == row["entity_type"]
            and entity.dxf.owner == owner
        ):
            actual = getattr(entity.dxf, row["field"])
        row["actual"] = actual
        if actual is None or not math.isclose(actual, row["expected"], rel_tol=1e-12):
            errors.append(
                f"{row['entity_type']} {row['handle']} {row['field']} "
                f"expected {row['expected']}, reopened as {actual}"
            )
    if errors:
        return {
            "status": "failed",
            "checks": rows,
            "error": "Saved height verification failed: " + ", ".join(errors),
        }
    return {"status": "verified", "checks": rows}
