"""Replay manual scan review against frozen native corners without invoking a model."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
from pathlib import Path
from statistics import median
from typing import Literal

import ezdxf
from pydantic import Field
from scripts.check_evaluation_corpus import Evaluation, Labels, ScanCase, Split, audit
from scripts.check_revision_corpus import (
    Artifact,
    Digest,
    Record,
    Text,
    digest,
    freeze,
    unique_fields,
)
from scripts.scan_rubric import inspect_page

from cad_dxf_agent.core.redline_location import ManualLocation, locate_redline


class Export(Artifact):
    sha256: Digest


class Observation(Record):
    project: Text
    case: Text
    sheet_sha256: Digest
    model_sha256: Digest
    page: int = Field(strict=True, gt=0)
    slot: int = Field(strict=True, ge=0)
    clicks: int = Field(strict=True, ge=0)
    seconds: float = Field(strict=True, gt=0, allow_inf_nan=False)
    attempts: list[Export]
    decision: Literal["accept", "abstain", "failed"]


class Run(Record):
    version: Literal[1]
    manifest_sha256: Digest
    split: Split
    reviewer: Text
    observations: list[Observation]


class Receipt(Record):
    version: Literal[1] = 1
    manifest_sha256: Digest
    run_sha256: Digest
    report: dict


def read(path: Path, pin: str | None) -> dict:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != pin:
        raise ValueError("Evidence changed.")
    record = json.loads(data, object_pairs_hook=unique_fields)
    if not isinstance(record, dict):
        raise ValueError("Expected a JSON record.")
    return record


def replay(sheet: Path, model: Path, page: int, slot: int, raw: dict) -> ManualLocation:
    # Accept the actual workstation download. Recompute the fit and targets from
    # its controls, including failed fits. Never score self-reported corners.
    saved = ManualLocation.model_validate_json(json.dumps(raw, allow_nan=False), strict=True)
    checked = locate_redline(sheet, model, page, slot, controls=saved)
    if not isinstance(checked, ManualLocation) or raw != checked.model_dump(mode="json"):
        raise ValueError("Manual registration differs from replay.")
    return checked


def score_page(case: ScanCase, root: Path, folder: Path, obs: Observation | None) -> dict:
    if not case.model or not case.reconciled:
        return {"outcome": "unlabeled"}
    labels = Labels.model_validate(read(root / case.reconciled.path, case.reconciled.sha256))
    rubric = labels.scan
    if rubric is None:
        raise ValueError("Missing scan rubric.")
    sheet, model = root / case.sheet.path, root / case.model.path
    page = inspect_page(rubric, sheet, case.page, model, labels.inputs, labels.unit)
    row = dict(page, page_type=case.sheet.format, expected=rubric.decision)
    if obs is None:
        return dict(row, outcome="missing")
    if (obs.sheet_sha256, obs.model_sha256, obs.page, obs.slot) != (
        case.sheet.sha256,
        case.model.sha256,
        case.page,
        rubric.slot,
    ):
        raise ValueError("Observation is for a different task.")
    attempts = [
        replay(sheet, model, case.page, rubric.slot, read(folder / item.path, item.sha256))
        for item in obs.attempts
    ]
    if any(
        a.frame.source_sha256 != obs.sheet_sha256 or a.drawing_sha256 != obs.model_sha256
        for a in attempts
    ):
        raise ValueError("Changed drawing during replay.")
    row.update(
        seconds=obs.seconds,
        clicks=obs.clicks,
        controls=[len(a.controls) for a in attempts],
        failed_fits=sum(a.status != "located" for a in attempts),
    )
    if obs.decision == "failed":
        return dict(row, outcome="failed")
    if obs.decision == "abstain":
        return dict(row, outcome="correct_abstention" if rubric.decision == "abstain" else "missed")
    corners = attempts[-1].model_corners if attempts else None
    if corners is None:
        raise ValueError("Accepted registration needs a located final export.")
    correct = rubric.model_corners is not None and all(
        math.dist(actual, reference) <= labels.tolerance
        for actual, reference in zip(corners, rubric.model_corners, strict=True)
    )
    return dict(row, outcome="verified" if correct else "wrong_accept")


def summarize(rows: list[dict]) -> dict:
    verified = [row for row in rows if row["outcome"] == "verified"]
    outcomes = {
        outcome: sum(row["outcome"] == outcome for row in rows)
        for outcome in (
            "verified",
            "correct_abstention",
            "missed",
            "failed",
            "wrong_accept",
            "missing",
            "unlabeled",
        )
    }
    return {
        "sheets": len(rows),
        "observed": sum("seconds" in r for r in rows),
        "recoveries": sum(r["failed_fits"] > 0 for r in verified),
        "sheets_with_failed_fits": sum(r.get("failed_fits", 0) > 0 for r in rows),
        "attempts": sum(len(r.get("controls", [])) for r in rows),
        "failed_fits": sum(r.get("failed_fits", 0) for r in rows),
        "clicks": sum(r.get("clicks", 0) for r in rows),
        "seconds": math.fsum(r.get("seconds", 0) for r in rows),
        "verified_median_seconds": median(r["seconds"] for r in verified) if verified else None,
        "verified_median_clicks": median(r["clicks"] for r in verified) if verified else None,
        **outcomes,
    }


def score(manifest_path: Path, pin: str, run_path: Path, run_pin: str) -> dict:
    manifest = Evaluation.model_validate(read(manifest_path, pin))
    run = Run.model_validate(read(run_path, run_pin))
    root = manifest_path.parent
    intake = audit(manifest, root, None)
    if run.manifest_sha256 != pin or intake["findings"] or intake["revisions"]["findings"]:
        raise ValueError("Invalid input freeze.")
    by_key = {(o.project, o.case): o for o in run.observations}
    if len(by_key) != len(run.observations):
        raise ValueError("Duplicate observation.")
    projects = []
    rows = []
    for project in manifest.projects:
        if project.split != run.split:
            continue
        current = []
        for case in project.cases:
            if not isinstance(case, ScanCase):
                continue
            observation = by_key.pop((project.id, case.id), None)
            if observation and (
                not case.model
                or any(r.reviewer.casefold() == run.reviewer.casefold() for r in case.reviews)
            ):
                raise ValueError("Unlabeled task or reviewer already saw answers.")
            current.append(score_page(case, root, run_path.parent, observation))
        if current:
            projects.append(dict(summarize(current), rows=current))
            rows.extend(current)
    if by_key or digest(manifest_path) != pin or digest(run_path) != run_pin:
        raise ValueError("Unknown observation or changed file.")
    coverage = {
        field: sum(bool(r.get(field)) for r in rows)
        for field in ("repeated_detail", "unreadable", "rotation", "cropped", "conflicting_inset")
    }
    summary = summarize(rows)
    if summary["wrong_accept"] or summary["missed"] or summary["failed"]:
        status = "failed"
    elif (
        not all(coverage.values())
        or summary["missing"]
        or summary["unlabeled"]
        or not summary["verified"]
    ):
        status = "incomplete"
    else:
        status = "measured"
    return {
        "status": status,
        "split": run.split,
        "intake_status": intake["status"],
        "coverage": coverage,
        **summary,
        "projects": projects,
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
            saved = json.loads(args.verify.read_bytes(), object_pairs_hook=unique_fields)
            if json.dumps(saved, sort_keys=True) != json.dumps(
                evidence.model_dump(), sort_keys=True
            ):
                raise ValueError("Receipt differs from replay.")
    except (
        OSError,
        ValueError,
        RecursionError,
        subprocess.CalledProcessError,
        ezdxf.DXFError,
        KeyError,
        IndexError,
        OverflowError,
        TypeError,
    ):
        report = {
            "status": "invalid",
            "error": "Check frozen evidence, scan run, exports and receipt.",
        }
    print(json.dumps(report, indent=2))
    return {"measured": 0, "failed": 1, "incomplete": 1, "invalid": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
