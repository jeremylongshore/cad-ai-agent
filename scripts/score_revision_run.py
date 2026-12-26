"""Score a timed revision review against the reconciled labels in a pinned corpus."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
from collections import Counter, defaultdict
from collections.abc import Iterable
from decimal import MAX_EMAX, MIN_EMIN, ROUND_UP, Decimal, DecimalException, localcontext
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, ValidationError, model_validator
from scripts.check_revision_corpus import (
    Digest,
    Manifest,
    Record,
    Text,
    audit,
    smoke_inventory,
    unique_fields,
)

Number = Annotated[float, Field(strict=True, allow_inf_nan=False)]
Nonnegative = Annotated[Number, Field(ge=0)]
Split = Literal["blind", "tuning"]


class Anchor(Record):
    model_config = ConfigDict(frozen=True)
    side: Literal["before", "after"]
    location: Text


class Quantity(Record):
    delta: Annotated[Decimal, Field(allow_inf_nan=False)]
    unit: Text


class Finding(Record):
    task: Text
    outcome: Literal["change", "unchanged", "abstain", "unsupported"]
    material: Text | None = None
    quantity: Quantity | None = None
    evidence: list[Anchor] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_result(self) -> Self:
        if self.outcome == "change" and self.material is None:
            raise ValueError("a change needs a material")
        if self.quantity and (
            self.outcome in ("abstain", "unsupported")
            or (self.outcome == "unchanged" and self.quantity.delta != 0)
        ):
            raise ValueError("quantity conflicts with outcome")
        if len(set(self.evidence)) != len(self.evidence):
            raise ValueError("duplicate evidence anchor")
        return self


class Expected(Finding):
    impact: Literal["normal", "high"]
    tolerance: Annotated[Decimal, Field(ge=0, allow_inf_nan=False)] = Decimal(0)

    @model_validator(mode="after")
    def check_rubric(self) -> Self:
        if self.outcome == "unsupported":
            raise ValueError("the reference must resolve the expected reviewer action")
        if self.outcome != "abstain" and not self.evidence:
            raise ValueError("a reference change or control needs source evidence")
        if self.tolerance and self.quantity is None:
            raise ValueError("a tolerance needs a reference quantity")
        return self


class Labels(Record):
    version: Literal[1]
    tasks: list[Expected] = Field(min_length=1)


class Observation(Record):
    project: Text
    pair: Text
    elapsed_seconds: Nonnegative
    overhead_seconds: Nonnegative
    findings: list[Finding]

    @model_validator(mode="after")
    def check_times(self) -> Self:
        if self.overhead_seconds > self.elapsed_seconds:
            raise ValueError("overhead exceeds elapsed time")
        return self


class Run(Record):
    version: Literal[1]
    system: Text
    manifest_sha256: Digest
    split: Split
    pairs: list[Observation]


def unique_index(items, key):
    indexed = {}
    for item in items:
        identity = key(item)
        if identity in indexed:
            raise ValueError("duplicate project/pair or task ID")
        indexed[identity] = item
    return indexed


def within_tolerance(actual: Decimal, expected: Decimal, tolerance: Decimal) -> bool:
    # The tolerance is exactly representable at this precision. Rounding the absolute
    # difference outward keeps values just outside the inclusive boundary outside it.
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, len(tolerance.as_tuple().digits))
        ctx.rounding = ROUND_UP
        return (actual - expected).copy_abs() <= tolerance


# Each reference quantity retains its unit even if the workflow supplied no usable delta.
QuantitySample = tuple[Quantity, Decimal | None]


def quantity_errors(samples: Iterable[QuantitySample]) -> dict:
    by_unit: dict[str, list[QuantitySample]] = defaultdict(list)
    for reference, reported in samples:
        by_unit[reference.unit].append((reference, reported))

    result = {}
    with localcontext() as ctx:
        ctx.prec = 28
        ctx.Emin, ctx.Emax = MIN_EMIN, MAX_EMAX
        for unit, group in sorted(by_unit.items()):
            magnitude = sum((ref.delta.copy_abs() for ref, _ in group), Decimal(0))
            deviations = [
                (value - ref.delta).copy_abs() for ref, value in group if value is not None
            ]
            error = sum(deviations, Decimal(0))
            complete = len(deviations) == len(group)
            result[unit] = {
                "expected": len(group),
                "comparable": len(deviations),
                "reference_magnitude": str(magnitude),
                "comparable_absolute_error": str(error) if deviations else None,
                "weighted_absolute_percentage_error": str(error / magnitude * 100)
                if complete and magnitude
                else None,
            }
    return result


def compare_pair(
    labels: Labels, observation: Observation | None
) -> tuple[Counter, list[dict], list[QuantitySample]]:
    expected = unique_index(labels.tasks, lambda item: item.task)
    found = unique_index(observation.findings if observation else [], lambda item: item.task)
    counts = Counter(expected_tasks=len(expected), reported_tasks=len(found))
    errors = []
    quantities: list[QuantitySample] = []
    for task, ref in expected.items():
        result = found.get(task)
        issues = []
        if result is None:
            issues.append("missing")
        elif result.outcome == "unsupported":
            issues.append("unsupported")
        elif result.outcome != ref.outcome:
            issues.append("wrong_outcome")
        answered = result is not None and result.outcome != "unsupported"
        counts["answered_tasks"] += answered
        counts["expected_high_impact"] += ref.impact == "high"
        counts["expected_changes"] += ref.outcome == "change"
        counts["matched_changes"] += bool(
            result and ref.outcome == result.outcome == "change" and ref.material == result.material
        )
        if ref.material is not None:
            counts["expected_materials"] += 1
            if answered and result.material == ref.material:
                counts["correct_materials"] += 1
            elif answered:
                issues.append("wrong_material")
        if ref.quantity is not None:
            counts["expected_quantities"] += 1
            reported_delta = None
            if answered:
                if result.quantity is None:
                    issues.append("missing_quantity")
                elif result.quantity.unit != ref.quantity.unit:
                    issues.append("wrong_unit")
                else:
                    reported_delta = result.quantity.delta
                    if within_tolerance(reported_delta, ref.quantity.delta, ref.tolerance):
                        counts["correct_quantities"] += 1
                    else:
                        issues.append("wrong_delta")
            quantities.append((ref.quantity, reported_delta))
        elif answered and result.quantity is not None:
            issues.append("unexpected_quantity")
        if ref.evidence:
            counts["expected_localizations"] += 1
            if answered and set(ref.evidence) == set(result.evidence):
                counts["correct_localizations"] += 1
            elif answered:
                issues.append("wrong_location")
        if ref.outcome == "abstain":
            counts["expected_abstentions"] += 1
            counts["correct_abstentions"] += not issues
        if issues:
            error = {"task": task, "impact": ref.impact, "errors": issues}
            if any(issue in ("wrong_unit", "wrong_delta", "missing_quantity") for issue in issues):
                error["expected_quantity"] = ref.quantity.model_dump(mode="json")
                error["reported_quantity"] = (
                    result.quantity.model_dump(mode="json") if result.quantity else None
                )
            errors.append(error)
            counts["high_impact_errors"] += ref.impact == "high"
        else:
            counts["exact_tasks"] += 1
    counts["reported_abstentions"] = sum(f.outcome == "abstain" for f in found.values())
    counts["reported_changes"] = sum(f.outcome == "change" for f in found.values())
    for task in sorted(found.keys() - expected.keys()):
        errors.append({"task": task, "errors": ["unexpected"]})
    return counts, errors, quantities


METRICS = [
    "expected_tasks",
    "reported_tasks",
    "answered_tasks",
    "exact_tasks",
    "expected_changes",
    "reported_changes",
    "matched_changes",
    "expected_materials",
    "correct_materials",
    "expected_quantities",
    "correct_quantities",
    "expected_localizations",
    "correct_localizations",
    "expected_abstentions",
    "reported_abstentions",
    "correct_abstentions",
    "expected_high_impact",
    "high_impact_errors",
]


def timing(values):
    if not values:
        return {"n": 0, "median": None, "p90": None}
    ordered = sorted(values)
    lo = ordered[(len(ordered) - 1) // 2]
    hi = ordered[len(ordered) // 2]
    return {
        "n": len(values),
        "median": (lo + hi) / 2 if lo < 0 < hi else lo + (hi - lo) / 2,
        "p90": ordered[math.ceil(0.9 * len(ordered)) - 1],
    }


def summarize(rows):
    counts: Counter[str] = Counter()
    issues: Counter[str] = Counter()
    elapsed, overhead = [], []
    for row in rows:
        counts.update(row["counts"])
        for error in row["errors"]:
            issues.update(error["errors"])
        if row["elapsed_seconds"] is not None:
            elapsed.append(row["elapsed_seconds"])
            overhead.append(row["overhead_seconds"])

    def rate(correct, total):
        return counts[correct] / counts[total] if counts[total] else None

    return {
        "rates": {
            "task_coverage": rate("answered_tasks", "expected_tasks"),
            "exact_task_recall": rate("exact_tasks", "expected_tasks"),
            "material_change_precision": rate("matched_changes", "reported_changes"),
            "material_change_recall": rate("matched_changes", "expected_changes"),
            "quantity_accuracy": rate("correct_quantities", "expected_quantities"),
            "localization_accuracy": rate("correct_localizations", "expected_localizations"),
            "abstention_recall": rate("correct_abstentions", "expected_abstentions"),
        },
        "quantity_error_by_unit": quantity_errors(
            q for row in rows for q in row["quantity_samples"]
        ),
        "pairs": len(rows),
        "missing_pairs": len(rows) - len(elapsed),
        "counts": {key: counts[key] for key in METRICS},
        "errors": dict(sorted(issues.items())),
        "elapsed_seconds": timing(elapsed),
        "overhead_seconds": timing(overhead),
    }


def parse(raw, schema):
    return schema.model_validate(
        json.loads(raw, parse_float=Decimal, object_pairs_hook=unique_fields)
    )


def score_run(
    manifest: Manifest,
    directory: Path,
    expected_pin: str,
    split: Split,
    run_path: Path,
    intake: dict,
) -> dict:
    run_bytes = run_path.read_bytes()
    run = parse(run_bytes, Run)
    if (run.manifest_sha256, run.split) != (expected_pin, split):
        raise ValueError("run differs from the selected split or manifest pin")
    observations = unique_index(run.pairs, lambda p: (p.project, p.pair))
    rows = []
    groups: dict[str, defaultdict[str, list[dict]]] = {
        "project": defaultdict(list),
        "format": defaultdict(list),
    }
    for project in manifest.projects:
        if project.split != split:
            continue
        for pair in project.pairs:
            labels = pair.reconciled
            if labels is None:
                raise ValueError("missing reconciled labels")
            raw_labels = (directory / labels.path).read_bytes()
            if hashlib.sha256(raw_labels).hexdigest() != labels.sha256:
                raise ValueError("reconciled labels differ from the frozen SHA-256")
            observation = observations.pop((project.id, pair.id), None)
            counts, errors, quantities = compare_pair(parse(raw_labels, Labels), observation)
            fmt = f"{pair.before.format} -> {pair.after.format}"
            row = {
                "project": project.id,
                "pair": pair.id,
                "format": fmt,
                "elapsed_seconds": observation.elapsed_seconds if observation else None,
                "overhead_seconds": observation.overhead_seconds if observation else None,
                "quantity_samples": quantities,
                "counts": counts,
                "errors": errors,
            }
            rows.append(row)
            groups["project"][project.id].append(row)
            groups["format"][fmt].append(row)
    if observations or not rows:
        raise ValueError("unknown pair, pair outside selected split, or empty split")
    report = {
        "version": 1,
        "system": run.system,
        "split": split,
        "manifest_sha256": expected_pin,
        "run_sha256": hashlib.sha256(run_bytes).hexdigest(),
        "corpus_status": intake["status"],
        "corpus_remaining": intake["remaining"],
        "status": "failed" if any(r["errors"] for r in rows) else "passed",
        "overall": summarize(rows),
        **{
            f"by_{dim}": {k: summarize(rs) for k, rs in group.items()}
            for dim, group in groups.items()
        },
        "pairs": rows,
    }
    for row in rows:
        row["quantity_error_by_unit"] = quantity_errors(row.pop("quantity_samples"))
    return report


def pair_status(row: dict) -> str:
    if row["elapsed_seconds"] is None:
        return "missing"
    return "failed" if row["errors"] else "passed"


def paired_timing(candidate: dict, baseline: dict) -> dict:
    pairs = []
    attempted, correct = [], []
    baseline_rows = {(r["project"], r["pair"]): r for r in baseline["pairs"]}
    for row in candidate["pairs"]:
        other = baseline_rows[row["project"], row["pair"]]
        candidate_status, baseline_status = pair_status(row), pair_status(other)
        result = {
            "project": row["project"],
            "pair": row["pair"],
            "candidate_status": candidate_status,
            "baseline_status": baseline_status,
            "elapsed_seconds_saved": None,
            "overhead_seconds_saved": None,
        }
        if "missing" not in (candidate_status, baseline_status):
            for field in ("elapsed_seconds", "overhead_seconds"):
                result[f"{field}_saved"] = other[field] - row[field]
            attempted.append(result)
            if candidate_status == baseline_status == "passed":
                correct.append(result)
        pairs.append(result)

    def summary(subset):
        return {
            field: timing([pair[field] for pair in subset])
            for field in ("elapsed_seconds_saved", "overhead_seconds_saved")
        }

    return {
        "expected_pairs": len(pairs),
        "both_attempted": summary(attempted),
        "both_correct": summary(correct),
        "pairs": pairs,
    }


def score(
    manifest_path: Path,
    expected_pin: str,
    split: Split,
    run_path: Path,
    baseline_path: Path | None = None,
) -> dict:
    raw = manifest_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_pin:
        raise ValueError("manifest differs from the frozen SHA-256")
    manifest = parse(raw, Manifest)
    directory = manifest_path.parent
    intake = audit(manifest, directory, smoke_inventory())
    if intake["findings"]:
        raise ValueError("corpus audit found invalid evidence; inspect the private intake report")
    candidate = score_run(manifest, directory, expected_pin, split, run_path, intake)
    if baseline_path is None:
        return candidate
    baseline = score_run(manifest, directory, expected_pin, split, baseline_path, intake)
    return {
        "version": 1,
        "status": "passed" if candidate["status"] == baseline["status"] == "passed" else "failed",
        "candidate": candidate,
        "baseline": baseline,
        "paired_timing": paired_timing(candidate, baseline),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--expect-manifest-sha256", required=True)
    parser.add_argument("--split", choices=("tuning", "blind"), required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument(
        "--baseline-run", type=Path, help="Compare reviewed times on matching drawing pairs"
    )
    args = parser.parse_args(argv)
    try:
        report = score(
            args.manifest, args.expect_manifest_sha256, args.split, args.run, args.baseline_run
        )
    except ValidationError as exc:
        report = {
            "status": "invalid",
            "errors": [{"field": e["loc"], "type": e["type"]} for e in exc.errors()],
        }
    except subprocess.CalledProcessError:
        report = {"status": "invalid", "error": "could not inventory the corpus in this checkout"}
    except DecimalException:
        report = {"status": "invalid", "error": "unsupported numeric magnitude"}
    except OSError:
        report = {"status": "invalid", "error": "could not read benchmark inputs"}
    except ValueError as exc:
        report = {"status": "invalid", "error": str(exc)}
    print(json.dumps(report, indent=2, allow_nan=False))
    return {"passed": 0, "failed": 1, "invalid": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
