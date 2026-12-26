"""Verify approved annotation fields on the bytes staged for delivery."""

from __future__ import annotations

import math
from pathlib import Path

import ezdxf
from ezdxf.entities import MText, Text

from ...models.comparison_schema import ApplyResult, RevisionOp, RevisionOpType
from ..dimension_regeneration import verify_dimensions
from .annotation_width import annotation_width, widths_match
from .annotations import capture_annotation


def verify_annotations(path: Path, ops: list[RevisionOp], applied: ApplyResult) -> dict[str, dict]:
    """Verify staged annotation and dimension changes before publication."""
    by_id = {op.op_id: op for op in ops}
    checks: dict[tuple[str, str], dict] = {}
    for attempt in applied.applied:
        if not attempt.success or attempt.op_type not in (
            RevisionOpType.MODIFY_TEXT,
            RevisionOpType.MODIFY_ATTRIBUTES,
        ):
            continue
        op = by_id[attempt.op_id]
        if op.op_type == RevisionOpType.MODIFY_TEXT and "mtext_columns" in op.forward:
            field, kind = "mtext_columns", "MTEXT"
        elif (
            op.op_type == RevisionOpType.MODIFY_ATTRIBUTES
            and op.forward.keys() == op.reverse.keys()
        ):
            if op.forward.keys() == {"annotation_width"}:
                field = "annotation_width"
                kind = "TEXT" if "width_factor" in op.forward[field] else "MTEXT"
            elif op.forward.keys() == {"char_height"}:
                field, kind = "char_height", "MTEXT"
            elif op.forward.keys() == {"height"}:
                field, kind = "height", "TEXT"
            else:
                continue
        else:
            continue
        checks[op.target_handle, field] = {
            "op_id": op.op_id,
            "handle": op.target_handle,
            "entity_type": kind,
            "field": field,
            "expected": op.forward[field],
        }

    reports: dict[str, dict] = {}
    for row in checks.values():
        key = {
            "mtext_columns": "mtext_content_verification",
            "annotation_width": "text_width_verification",
        }.get(row["field"], "text_height_verification")
        reports.setdefault(key, {"status": "verified", "checks": []})["checks"].append(row)
    if applied.dimension_updates:
        try:
            verify_dimensions(path, applied.dimension_updates)
            reports["dimension_verification"] = {
                "status": "verified",
                "checks": [u.model_dump(mode="json") for u in applied.dimension_updates],
            }
        except (ValueError, OSError, ezdxf.DXFError) as exc:
            reports["dimension_verification"] = {"status": "failed", "error": str(exc)}
    if not checks:
        return reports
    try:
        saved = ezdxf.readfile(path)
        owner = saved.modelspace().layout_key
    except (OSError, ezdxf.DXFError, UnicodeError) as exc:
        for report in reports.values():
            report.update(status="failed", error=f"Cannot reopen staged DXF: {exc}")
        return reports

    for category, report in reports.items():
        if category == "dimension_verification":
            continue
        errors = []
        for row in report["checks"]:
            entity = saved.entitydb.get(row["handle"])
            actual: dict | list[str] | float | None = None
            if (
                entity is not None
                and entity.dxf.owner == owner
                and entity.dxftype() == row["entity_type"]
            ):
                if row["field"] == "annotation_width" and isinstance(entity, (Text, MText)):
                    record = capture_annotation(entity)
                    actual = annotation_width(
                        row["entity_type"], record, len(record.get("columns", {}).get("linked", []))
                    )
                elif isinstance(entity, MText) and row["field"] == "mtext_columns":
                    actual = (
                        [entity.text, *(c.text for c in entity.columns.linked_columns)]
                        if entity.columns
                        else [entity.text]
                    )
                else:
                    actual = getattr(entity.dxf, row["field"])
            row["actual"] = actual
            if row["field"] == "annotation_width":
                if not isinstance(actual, dict) or not widths_match(actual, row["expected"]):
                    errors.append(
                        f"{row['entity_type']} {row['handle']} reopened with different widths"
                    )
            elif row["field"] == "mtext_columns":
                if actual != row["expected"]:
                    errors.append(
                        f"MTEXT {row['handle']} reopened with different native column content"
                    )
            elif not isinstance(actual, (float, int)) or not math.isclose(
                actual, row["expected"], rel_tol=1e-12
            ):
                errors.append(
                    f"{row['entity_type']} {row['handle']} {row['field']} "
                    f"expected {row['expected']}, reopened as {actual}"
                )
        if errors:
            report.update(
                status="failed", error="Saved annotation verification failed: " + ", ".join(errors)
            )
    return reports


def verification_error(reports: dict[str, dict]) -> str:
    return ". ".join(r["error"] for r in reports.values() if r["status"] == "failed")
