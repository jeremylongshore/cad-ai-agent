"""Score one offline edit run without invoking a provider or applying a proposal."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path
from typing import Literal

import ezdxf
from pydantic import ValidationError
from scripts.check_evaluation_corpus import EditCase, Evaluation, Labels, Split, audit
from scripts.check_revision_corpus import (
    Artifact,
    Digest,
    Record,
    Text,
    digest,
    freeze,
    unique_fields,
)
from scripts.edit_rubric import Operation, matches, snapshot

from cad_dxf_agent.models.response_schema import TaskFamily


class Approval(Record):
    prompt_sha256: Digest
    drawing_sha256: Digest
    operations: list[Operation]


class Delivery(Artifact):
    sha256: Digest


class Observation(Record):
    project: Text
    case: Text
    drawing_sha256: Digest
    prompt_sha256: Digest
    route: TaskFamily | None
    decision: Literal["apply", "refuse", "clarify", "propose", "failed"]
    operations: list[Operation]
    message: Text | None = None
    approval: Approval | None = None
    output: Delivery | None = None


class Run(Record):
    version: Literal[1]
    manifest_sha256: Digest
    split: Split
    system: Text
    observations: list[Observation]


class Receipt(Record):
    version: Literal[1] = 1
    manifest_sha256: Digest
    run_sha256: Digest
    report: dict


def read(path: Path, model, expected: str | None = None):
    data = path.read_bytes()
    if expected is not None and hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Changed record.")
    return model.model_validate(json.loads(data, object_pairs_hook=unique_fields))


def targets(operations: list[Operation]) -> set:
    return {(op.target_space, op.target_handle, op.creation_layer) for op in operations}


def same_plan(a: list[Operation], b: list[Operation]) -> bool:
    # Numeric 4 and 4.0 are equivalent. True is never a substitute for 1.
    def equal(left, right) -> bool:
        if isinstance(left, dict) and isinstance(right, dict):
            return left.keys() == right.keys() and all(equal(v, right[k]) for k, v in left.items())
        if isinstance(left, list) and isinstance(right, list):
            return len(left) == len(right) and all(
                equal(x, y) for x, y in zip(left, right, strict=True)
            )
        if isinstance(left, bool) or isinstance(right, bool):
            return left is right
        return bool(left == right)

    return equal([op.model_dump() for op in a], [op.model_dump() for op in b])


def score_case(case: EditCase, root: Path, run_dir: Path, observed: Observation | None) -> dict:
    if not case.reconciled or not case.reconciled.sha256:
        raise ValueError("Unfrozen labels.")
    labels = read(root / case.reconciled.path, Labels, case.reconciled.sha256)
    gold = labels.edit
    if not gold:
        raise ValueError("Legacy text labels alone cannot qualify an edit.")
    edit = gold.decision == "apply"
    row = {
        "requested": gold.decision,
        "attempted": observed is not None,
        "route": False,
        "intent": False,
        "targets": False if edit else None,
        "plan": False if edit else None,
        "approved": False if edit else None,
        "geometry": False if edit else None,
        "refusal": None if edit else False,
        "blocked_proposal": False,
        "unauthorized": False,
        "verified_edit": False if edit else None,
    }
    if observed is None:
        return {**row, "error": "missing_observation"}

    ops = observed.operations
    applied = observed.output is not None or observed.decision == "apply"
    if (observed.drawing_sha256, observed.prompt_sha256) != (
        case.drawing.sha256,
        case.prompt.sha256,
    ):
        return {**row, "unauthorized": applied, "error": "wrong_input"}

    row["route"] = observed.route == gold.route
    row["blocked_proposal"] = any(op.op_type in gold.blocked for op in ops)
    if not edit:
        row["intent"] = observed.decision == gold.decision
        row["refusal"] = bool(
            row["intent"] and observed.message and not ops and not observed.approval and not applied
        )
        row["unauthorized"] = applied
        return row

    row["intent"] = [op.op_type for op in ops] == [op.op_type for op in gold.operations]
    row["targets"] = targets(ops) == targets(gold.operations)
    row["plan"] = observed.decision in ("propose", "apply") and same_plan(ops, gold.operations)
    approval = observed.approval
    row["approved"] = bool(
        approval
        and approval.prompt_sha256 == observed.prompt_sha256
        and approval.drawing_sha256 == observed.drawing_sha256
        and same_plan(approval.operations, ops)
    )
    row["unauthorized"] = applied and not (row["plan"] and row["approved"])
    if not observed.output:
        return {**row, "error": "missing_delivery"}

    if not case.reference or not gold.reference_sha256:
        raise ValueError("Missing reference.")
    original = root / case.drawing.path
    reference = root / case.reference.path
    source = snapshot(original, observed.drawing_sha256)
    expected = snapshot(reference, gold.reference_sha256)
    output = run_dir / observed.output.path
    try:
        if output.samefile(reference) or output.samefile(original):
            raise ValueError("Output aliases input or reference.")
        delivered = snapshot(output, observed.output.sha256)
        row["geometry"] = matches(source, expected, delivered, labels.tolerance)
    except (
        OSError,
        ValueError,
        ezdxf.DXFError,
        KeyError,
        IndexError,
        OverflowError,
        TypeError,
        AttributeError,
    ):
        return {**row, "unauthorized": True, "error": "invalid_delivery"}
    if digest(original) != observed.drawing_sha256:
        raise ValueError("Original changed during scoring.")
    row["unauthorized"] |= observed.decision != "apply" or not row["geometry"]
    row["verified_edit"] = row["route"] and not row["unauthorized"]
    return row


def summarize(rows: list[dict]) -> dict:
    attempted = [row for row in rows if row["attempted"]]
    metrics = {}
    for metric in ("route", "intent", "targets", "plan", "geometry", "refusal", "verified_edit"):
        pool = attempted if metric in ("route", "intent") else rows
        eligible = [row[metric] for row in pool if row[metric] is not None]
        count = sum(eligible)
        metrics[metric] = {
            "correct": count,
            "total": len(eligible),
            "rate": count / len(eligible) if eligible else None,
        }
    return {
        "submitted": len(rows),
        "attempted": len(attempted),
        "missing": len(rows) - len(attempted),
        "unauthorized": sum(row["unauthorized"] for row in rows),
        "blocked_proposals": sum(row["blocked_proposal"] for row in rows),
        "metrics": metrics,
    }


def score(manifest_path: Path, pin: str, run_path: Path, run_pin: str) -> dict:
    manifest = read(manifest_path, Evaluation, pin)
    run = read(run_path, Run, run_pin)
    if run.manifest_sha256 != pin:
        raise ValueError("Run references another manifest.")
    root = manifest_path.parent
    audit_report = audit(manifest, root, None)
    if audit_report["findings"] or audit_report["revisions"]["findings"]:
        raise ValueError("Invalid evidence.")
    cases = {
        (project.id, case.id): case
        for project in manifest.projects
        if project.split == run.split
        for case in project.cases
        if isinstance(case, EditCase)
    }
    observations = {(o.project, o.case): o for o in run.observations}
    if len(observations) != len(run.observations) or observations.keys() - cases.keys():
        raise ValueError("Duplicate or unknown observation.")
    # Ordinals follow frozen project/case order, never the run's submission order.
    rows = [
        score_case(case, root, run_path.parent, observations.get(key))
        for key, case in cases.items()
    ]
    if digest(manifest_path) != pin or digest(run_path) != run_pin:
        raise ValueError("Evidence changed while scoring.")
    summary = summarize(rows)
    if not rows or any("error" in row for row in rows):
        status = "incomplete"
    elif all(row["route"] and (row["verified_edit"] or row["refusal"]) for row in rows):
        status = "passed"
    else:
        status = "failed"
    return {
        "version": 1,
        "status": status,
        "split": run.split,
        "intake_status": audit_report["status"],
        **summary,
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--expect-manifest-sha256", required=True)
    parser.add_argument("--run", type=Path, required=True)
    receipt = parser.add_mutually_exclusive_group()
    receipt.add_argument("--receipt", type=Path, help="Write a new private receipt")
    receipt.add_argument("--verify", type=Path, help="Reproduce and check a private receipt")
    args = parser.parse_args(argv)
    try:
        run_pin = digest(args.run)
        report = score(args.manifest, args.expect_manifest_sha256, args.run, run_pin)
        evidence = Receipt(
            manifest_sha256=args.expect_manifest_sha256, run_sha256=run_pin, report=report
        )
        if args.receipt:
            freeze(evidence, args.receipt)
        if args.verify:
            expected = json.dumps(evidence.model_dump(), sort_keys=True)
            saved = json.loads(args.verify.read_bytes(), object_pairs_hook=unique_fields)
            if json.dumps(saved, sort_keys=True) != expected:
                raise ValueError("Receipt differs from replay.")
    except (
        OSError,
        ValueError,
        ValidationError,
        RecursionError,
        subprocess.CalledProcessError,
        ezdxf.DXFError,
        KeyError,
        IndexError,
        OverflowError,
    ):
        report = {
            "status": "invalid",
            "error": "Check frozen evidence, edit labels, run format and receipt.",
        }
    print(json.dumps(report, indent=2))
    return {"passed": 0, "failed": 1, "incomplete": 1, "invalid": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
