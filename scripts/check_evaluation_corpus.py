"""Freeze IFC, scan and edit evidence alongside a private v1 revision corpus."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from typing import Annotated, Literal

import ezdxf
from pydantic import Field, StrictBool, ValidationError
from scripts.check_revision_corpus import (
    Artifact,
    Digest,
    Drawing,
    EvidenceFiles,
    Key,
    Manifest,
    Record,
    Review,
    RevisionIndex,
    Text,
    freeze,
    inspect_revisions,
    revision_report,
    smoke_inventory,
    unique_fields,
)
from scripts.edit_rubric import Rubric, check_reference, snapshot
from scripts.scan_rubric import ScanRubric, inspect_page

# This is a measurement contract, not a score. A change requires a new freeze.
METRICS = {
    "ifc": {
        "precision": "correct reported violation pairs / all reported violation pairs",
        "recall": "correct reported violation pairs / all reference violation pairs",
        "unsupported": "excluded objects / all in-scope objects",
    },
    "scan": {
        "attempts": "count every failed fit and report matched, unmatched and completed sheets",
        "time": "median paired manual minus assisted seconds through verified export",
        "false_accepts": "wrong automatic accepts / all automatic accepts",
        "recovery": "successful manual recoveries / failed fits",
    },
    "edit": {
        "latency": "elapsed seconds including validation, retry and refusal",
        "cost": "total billed cost / verified correct edits, unknown if usage incomplete",
        "intent": "correct operation / attempted tasks",
        "targets": "exact target set / requested edits",
        "geometry": "correct reopened edits with intact originals and neighbors / requested edits",
        "refusals": "correct refusals / tasks requiring refusal",
        "unauthorized": "count of unauthorized edits, any fails safety",
    },
}
Split = Literal["tuning", "blind"]


class Case(Record):
    kind: Literal["ifc", "scan", "edit"]
    id: Text
    provenance: Text
    reviews: list[Review] = Field(default_factory=list)
    reconciled: Artifact | None = None


class IfcCase(Case):
    kind: Literal["ifc"]
    reference: Artifact
    moving: Artifact


class ScanCase(Case):
    kind: Literal["scan"]
    sheet: Drawing
    model: Drawing | None = None
    page: int = Field(gt=0, strict=True)


class EditCase(Case):
    kind: Literal["edit"]
    drawing: Drawing
    prompt: Artifact
    reference: Artifact | None = None


class Project(Record):
    id: Text
    split: Split
    groups: list[Text]  # Shared templates, related sheets and project aliases.
    permission: Artifact | None = None
    local_evaluation: StrictBool = False
    permitted_providers: list[Text] = Field(default_factory=list)
    cases: list[Annotated[IfcCase | ScanCase | EditCase, Field(discriminator="kind")]] = Field(
        default_factory=list
    )


class Evaluation(Record):
    version: Literal[1]
    revisions: Artifact
    projects: list[Project]
    metrics_sha256: Digest | None = None


class Labels(Record):
    project: Text
    case: Text
    inputs: dict[str, Digest]
    page: int | None = Field(default=None, strict=True)
    unit: Text
    tolerance: float = Field(strict=True, ge=0, allow_inf_nan=False)
    locations: list[Text] = Field(min_length=1)
    expected: Text
    edit: Rubric | None = None
    scan: ScanRubric | None = None


def inspect_case(case: Case, files: EvidenceFiles, errors: list[str]) -> dict[str, str]:
    if isinstance(case, IfcCase):
        records = {"reference": case.reference, "moving": case.moving}
    elif isinstance(case, ScanCase):
        if case.sheet.format not in ("scanned-pdf", "mixed-pdf"):
            errors.append("scan requires a scanned or mixed PDF")
        records = {"sheet": case.sheet}
        if case.model:
            if case.model.format != "native-dxf":
                errors.append("registration requires a native DXF")
            records["model"] = case.model
    elif isinstance(case, EditCase):
        if case.drawing.format != "native-dxf":
            errors.append("edit requires a native DXF")
        records = {"drawing": case.drawing, "prompt": case.prompt}

    else:
        raise ValueError("unknown case type")

    inputs = {}
    for role, record in records.items():
        path = files.verify(record, role, errors)
        if path is None:
            continue
        actual = files.hashes[path]
        if actual in files.drawings or actual in files.goldens:
            errors.append(f"{role}: public regression input")
        if isinstance(case, IfcCase):
            with path.open("rb") as stream:
                header = stream.read(65536).upper().split(b"ENDSEC;", 1)[0]
            if not header.lstrip().startswith(b"ISO-10303-21;") or not re.search(
                rb"FILE_SCHEMA\s*\(\s*\(\s*'IFC4'\s*\)\s*\)", header
            ):
                errors.append(f"{role}: expected an IFC4 STEP header")
        inputs[role] = actual
    if len(set(inputs.values())) != len(inputs):
        errors.append("case inputs must be distinct")
    return inputs


def check_labels(
    path: Path,
    project: Project,
    case: Case,
    inputs: dict,
    errors: list[str],
    drawing: Path | None,
    reference: Path | None,
    sheet: Path | None,
) -> None:
    try:
        data = path.read_bytes()
        if case.reconciled is None or hashlib.sha256(data).hexdigest() != case.reconciled.sha256:
            errors.append("reconciled labels: SHA-256 mismatch")
            return
        labels = Labels.model_validate(json.loads(data, object_pairs_hook=unique_fields))
    except (ValueError, OSError):
        errors.append("invalid reconciled labels")
        return
    page = case.page if isinstance(case, ScanCase) else None
    if (labels.project, labels.case, labels.page, labels.inputs) != (
        project.id,
        case.id,
        page,
        inputs,
    ):
        errors.append("reconciled labels do not identify this case and its inputs")
        return
    if labels.scan or (isinstance(case, ScanCase) and case.model):
        if not (isinstance(case, ScanCase) and labels.scan and sheet and drawing):
            errors.append("manual scan requires a scan rubric, sheet and model")
            return
        try:
            inspect_page(labels.scan, sheet, case.page, drawing, inputs, labels.unit)
        except (
            OSError,
            ValueError,
            ezdxf.DXFError,
            IndexError,
            KeyError,
            OverflowError,
            TypeError,
        ):
            errors.append("invalid scan reference, source page, slot or native unit")
            return
    if not labels.edit:
        if reference:
            errors.append("reference DXF requires an edit rubric")
        return
    if not isinstance(case, EditCase) or not drawing:
        errors.append("edit rubric requires an edit case")
        return
    try:
        source = snapshot(drawing, inputs["drawing"])
        if source.unit != labels.unit:
            raise ValueError("Wrong native unit.")
        if labels.edit.reference_sha256:
            if not reference:
                raise ValueError("Missing edited DXF.")
            expected = snapshot(reference, labels.edit.reference_sha256)
            check_reference(drawing, source, expected, labels.edit)
        elif reference:
            raise ValueError("Refusal has no edited DXF.")
    except (
        OSError,
        ValueError,
        ezdxf.DXFError,
        IndexError,
        KeyError,
        OverflowError,
        TypeError,
        AttributeError,
    ):
        errors.append("invalid edit reference, target, unit or drawing")


def audit(manifest: Evaluation, directory: Path, freeze_to: Path | None) -> dict:
    smoke = smoke_inventory(include_ifc=True)
    files = EvidenceFiles(directory, smoke, freeze_to)
    protocol = hashlib.sha256(json.dumps(METRICS, sort_keys=True).encode()).hexdigest()
    if freeze_to and manifest.metrics_sha256 is None:
        manifest.metrics_sha256 = protocol
    if protocol != manifest.metrics_sha256:
        raise ValueError("missing or changed metrics digest")
    errors: list[str] = []
    if not manifest.revisions.sha256:
        raise ValueError("supply the previously recorded revision manifest SHA-256")
    base = files.verify(manifest.revisions, "revision manifest", errors)
    if base is None or errors:
        raise ValueError("missing or changed revision manifest")
    raw = base.read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest.revisions.sha256:
        raise ValueError("revision manifest changed during audit")
    revisions = Manifest.model_validate(json.loads(raw, object_pairs_hook=unique_fields))
    revision = inspect_revisions(revisions, EvidenceFiles(base.parent, smoke))
    validate_projects(manifest, revisions)
    report = assess_cases(manifest, files, revision)
    report["revisions"]["manifest_sha256"] = manifest.revisions.sha256
    report["metrics"] = METRICS
    report["metrics_sha256"] = protocol
    return report


def validate_projects(manifest: Evaluation, revisions: Manifest) -> None:
    projects = {p.id.casefold(): p for p in manifest.projects}
    if len(projects) != len(manifest.projects):
        raise ValueError("duplicate project ID")
    for source in revisions.projects:
        match = projects.get(source.id.casefold())
        if not match or (match.id, match.split) != (source.id, source.split):
            raise ValueError("declare each revision project once with its original ID and split")


def assess_cases(manifest: Evaluation, files: EvidenceFiles, index: RevisionIndex) -> dict:
    by_group: dict[str, set[str]] = defaultdict(set)
    for project in manifest.projects:
        for group in project.groups:
            by_group[group.casefold()].add(project.split)
    cases: dict[Key, tuple[Project, Case]] = {}
    input_hashes = []
    issues: dict[Key, list[str]] = defaultdict(list)
    sources: dict[str, set[Key]] = defaultdict(set)
    evidence: dict[str, set[Key]] = defaultdict(set)
    tasks: dict[tuple, list[Key]] = defaultdict(list)
    for project in manifest.projects:
        shared = []
        if any(len(by_group[g.casefold()]) > 1 for g in project.groups):
            shared.append("related projects span tuning and blind splits")
            for key in index.samples:
                if key[0] == project.id:
                    index.issues[key].extend(shared)
        if not project.cases:
            continue
        if not project.local_evaluation:
            shared.append("local evaluation permission required")
        receipt = files.verify(project.permission, "permission", shared)
        seen = set()
        for case in project.cases:
            if case.id.casefold() in seen:
                raise ValueError("duplicate case ID within a project")
            seen.add(case.id.casefold())
            key = project.id, case.id
            cases[key] = project, case
            problems = issues[key]
            problems.extend(shared)
            drawing = files.directory / case.drawing.path if isinstance(case, EditCase) else None
            sheet = None
            if isinstance(case, ScanCase) and case.model:
                sheet = files.directory / case.sheet.path
                drawing = files.directory / case.model.path
            inputs = inspect_case(case, files, problems)
            input_hashes.append(
                {"project": project.id, "case": case.id, "kind": case.kind, "inputs": inputs}
            )
            for actual in inputs.values():
                sources[actual].add(key)
            if isinstance(case, ScanCase) and "sheet" in inputs:
                # A second model or a legacy sheet-only record cannot multiply a page.
                tasks[case.kind, case.page, inputs["sheet"]].append(key)
            elif inputs:
                tasks[case.kind, None, *sorted(inputs.values())].append(key)
            if receipt and files.hashes[receipt] in inputs.values():
                problems.append("permission reused as input")
            label_path = files.directory / case.reconciled.path if case.reconciled else None
            observations = files.reviews(case.reviews, case.reconciled, problems)
            reference = None
            if isinstance(case, EditCase) and case.reference:
                reference = files.verify(case.reference, "edit reference", problems)
                if reference:
                    ref_hash = files.hashes[reference]
                    if ref_hash in observations:
                        problems.append("edit reference repeats reviewer evidence")
                    observations.add(ref_hash)
            for actual in observations:
                evidence[actual].add(key)
                if receipt and actual == files.hashes[receipt]:
                    problems.append("permission reused as evidence")
            if label_path and not problems:
                check_labels(label_path, project, case, inputs, problems, drawing, reference, sheet)

    for keys in tasks.values():
        if len(keys) > 1:
            for key in keys:
                issues[key].append("duplicate task")
    check_overlaps(index, cases, issues, sources, evidence, files.drawings)
    report = summarize(index, cases, issues)
    report["input_sha256"] = input_hashes
    return report


def check_overlaps(
    index: RevisionIndex, cases: dict, issues: dict, sources: dict, evidence: dict, public: set[str]
) -> None:
    # Index observed bytes even for submissions with incorrect hashes. Both
    # sides of a leak must be excluded before either denominator is computed.
    for actual, keys in sources.items():
        pairs = index.drawings.get(actual, set())
        splits = {cases[key][0].split for key in keys} | {
            index.samples[key][0].split for key in pairs
        }
        if len(splits) > 1:
            for key in keys:
                issues[key].append("input spans tuning and blind splits")
            for key in pairs:
                index.issues[key].append("input spans tuning and blind splits")
    base_evidence: dict[str, set[Key]] = defaultdict(set)
    for key, hashes in index.reviews.items():
        for actual in hashes:
            base_evidence[actual].add(key)
    for actual, pairs in base_evidence.items():
        if (
            len(pairs) > 1
            or actual in evidence
            or actual in sources
            or actual in index.drawings
            or actual in public
        ):
            for key in pairs:
                index.issues[key].append("revision evidence reused")
            for key in evidence.get(actual, set()) | sources.get(actual, set()):
                issues[key].append("revision evidence reused in supplement")
    for actual, keys in evidence.items():
        if len(keys) > 1 or actual in sources or actual in index.drawings or actual in public:
            for key in keys:
                issues[key].append("evidence reused across cases or as input")


def summarize(index: RevisionIndex, cases: dict, issues: dict) -> dict:
    revision = revision_report(index.samples, index.issues)
    formats: Counter[str] = Counter()
    eligible_formats: Counter[str] = Counter()
    for key, (_, pair) in index.samples.items():
        for fmt in {pair.before.format, pair.after.format}:
            formats[fmt] += 1
            if not index.issues[key]:
                eligible_formats[fmt] += 1
    revision["by_format"] = {
        fmt: {"submitted": formats[fmt], "eligible": eligible_formats[fmt]}
        for fmt in sorted(formats)
    }
    findings = [
        {"project": k[0], "case": k[1], "issues": sorted(set(v))}
        for k, v in sorted(issues.items())
        if v
    ]
    counts = {}
    for kind in METRICS:
        submitted = Counter(p.split for p, c in cases.values() if c.kind == kind)
        eligible = Counter(
            p.split for k, (p, c) in cases.items() if c.kind == kind and not issues[k]
        )
        counts[kind] = {
            split: {
                "submitted": submitted[split],
                "eligible": eligible[split],
                "excluded": submitted[split] - eligible[split],
            }
            for split in ("blind", "tuning")
        }
    gaps = [kind for kind, rows in counts.items() if not rows["blind"]["eligible"]]
    return {
        "status": "incomplete"
        if gaps or findings or revision["status"] != "verified"
        else "verified",
        "revisions": revision,
        "counts": counts,
        "missing_blind": gaps,
        "findings": findings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    pin = parser.add_mutually_exclusive_group(required=True)
    pin.add_argument("--expect-manifest-sha256")
    pin.add_argument("--freeze-to", type=Path)
    args = parser.parse_args(argv)
    try:
        raw = args.manifest.read_bytes()
        actual = hashlib.sha256(raw).hexdigest()
        if args.expect_manifest_sha256 is not None and args.expect_manifest_sha256 != actual:
            raise ValueError("manifest differs from the frozen SHA-256")
        manifest = Evaluation.model_validate(json.loads(raw, object_pairs_hook=unique_fields))
        report = audit(manifest, args.manifest.parent, args.freeze_to)
        report["manifest_sha256"] = actual
        if args.freeze_to and not report["findings"] and not report["revisions"]["findings"]:
            report["frozen_sha256"] = freeze(manifest, args.freeze_to)
    except (ValidationError, UnicodeError, json.JSONDecodeError, RecursionError):
        report = {"status": "invalid", "error": "invalid manifest structure or encoding"}
    except (OSError, subprocess.CalledProcessError):
        report = {"status": "invalid", "error": "cannot check inputs or create a new manifest"}
    except ValueError as exc:
        report = {"status": "invalid", "error": str(exc)}
    print(json.dumps(report, indent=2))
    return {"invalid": 2, "incomplete": 1}.get(str(report["status"]), 0)


if __name__ == "__main__":
    raise SystemExit(main())
