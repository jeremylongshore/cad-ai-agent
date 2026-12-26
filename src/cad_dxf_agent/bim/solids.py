"""Verified solid pair checks in the reviewed reference frame."""

from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import sys
from collections import Counter
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated, Literal, Self

import numpy as np
from pydantic import Field, ValidationError, model_validator

from .federation import Federation, Model, federate
from .inventory import Digest, Guid, Locator, Matrix, Point, _Record, snapshot

MAX_SOLIDS = 2_000
ClassName = Annotated[str, Field(pattern=r"^Ifc[A-Za-z0-9]+$", max_length=128)]
Distance = Annotated[float, Field(ge=0)]
Boxes = dict[Guid, tuple[float, float, float, float, float, float]]


class Policy(_Record):
    clearance_m: Distance = 0.0
    contact_m: Annotated[float, Field(ge=1e-7)] = 1e-6
    touch_policy: Literal["flag", "allow"] = "flag"
    classes: tuple[ClassName, ClassName] | None = None


class Measurement(_Record):
    gap_m: Distance
    common_m3: Distance
    witnesses_m: tuple[Point, Point]
    contained: Literal["reference", "moving", "both"] | None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if abs(math.dist(*self.witnesses_m) - self.gap_m) > 1e-7:
            raise ValueError("Witness points disagree with the gap")
        if self.common_m3 and self.gap_m > 1e-7:
            raise ValueError("Nonzero gap for intersecting solids")
        if self.contained and not self.common_m3:
            raise ValueError("Containment needs common volume")
        return self


class _Pair(_Record):
    left: Guid
    right: Guid
    evidence: Measurement | None


class _Reply(_Record):
    backend: str
    hashes: tuple[Digest, Digest]
    excluded: tuple[tuple[Guid, ...], tuple[Guid, ...]]
    bounds: tuple[Boxes, Boxes]
    tested: tuple[_Pair, ...] | None


class Finding(_Record):
    pair_id: Digest
    reference: Locator
    moving: Locator
    kind: Literal[
        "penetration", "containment", "coincident", "touch", "clearance", "separated", "review"
    ]
    violation: bool | None
    evidence: Measurement | None


class Exclusion(_Record):
    source: Locator
    reason: str


class SolidReport(_Record):
    schema_version: Literal[1] = 1
    operation: Literal["ifc.solid_check"] = "ifc.solid_check"
    policy: Policy
    alignment_id: Digest | None
    alignment_confirmed: bool
    moving_to_reference_m: Matrix | None
    reference: Model
    moving: Model
    ocp_version: str | None
    status: Literal["review", "complete"]
    reasons: tuple[str, ...]
    filtered_pairs: int
    eligible_pairs: int
    pruned_pairs: int | None
    exclusions: tuple[Exclusion, ...]
    results: tuple[Finding, ...]
    violation_count: int | None


def pair_key(a: Locator, b: Locator) -> str:
    identity = sorted((item.source_sha256, item.global_id) for item in (a, b))
    return hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()


def classify(pair: _Pair, a: Locator, b: Locator, policy: Policy) -> Finding:
    info = pair.evidence
    key = pair_key(a, b)
    kind: str
    violation: bool | None
    if info is None:
        kind, violation = "review", None
    elif info.common_m3:
        if info.contained == "both":
            kind = "coincident"
        else:
            kind = "containment" if info.contained else "penetration"
        violation = True
    elif info.gap_m <= policy.contact_m:
        kind = "touch"
        violation = policy.touch_policy == "flag" or info.gap_m + 1e-9 < policy.clearance_m
    elif info.gap_m + 1e-9 < policy.clearance_m:
        kind, violation = "clearance", True
    else:
        kind, violation = "separated", False
    return Finding.model_validate(
        dict(
            pair_id=key,
            reference=a,
            moving=b,
            kind=kind,
            violation=violation,
            evidence=info,
        )
    )


def _run(paths, models, ids, transform, policy: Policy) -> _Reply:
    data = [snapshot(path) for path in paths]
    inputs = []
    for raw, model, selected in zip(data, models, ids, strict=True):
        digest = hashlib.sha256(raw).hexdigest()
        if digest != model.source_sha256:
            raise ValueError("IFC source changed after alignment review")
        inputs.append({"size": len(raw), "sha256": digest, "ids": selected})
    header = json.dumps(
        {
            "inputs": inputs,
            "transform": transform,
            "classes": sorted(policy.classes) if policy.classes else None,
            "margin": max(policy.clearance_m, policy.contact_m),
        },
        allow_nan=False,
    ).encode()
    worker = Path(__file__).with_name("solid_worker.py")
    try:
        result = subprocess.run(  # noqa: S603 - fixed interpreter and packaged worker
            [sys.executable, "-I", str(worker)],
            input=header + b"\n" + b"".join(data),
            timeout=90,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"},
        )
    except subprocess.TimeoutExpired:
        raise ValueError("IFC solid worker exceeded 90 seconds") from None
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"IFC solid worker failed (exit {exc.returncode})") from None
    try:
        reply = _Reply.model_validate_json(result.stdout)
    except ValidationError:
        raise ValueError("Invalid solid evidence") from None
    if reply.hashes != tuple(m.source_sha256 for m in models):
        raise ValueError("Solid worker returned different source revisions")
    return reply


def _selection(models, policy: Policy):
    """Count eligible pairs by class without expanding a model cross product."""
    by_class = [Counter(row.ifc_class for row in m.elements) for m in models]
    if policy.classes:
        allowed = set((policy.classes, policy.classes[::-1]))
        eligible = sum(by_class[0][x] * by_class[1][y] for x, y in allowed)
    else:
        eligible = models[0].eligible * models[1].eligible
    ids: list[dict[str, str]] = [{}, {}]
    exclusions = []
    for side, model in enumerate(models):
        for row in model.elements:
            if policy.classes and not any(
                row.ifc_class == x and by_class[1 - side][y] for x, y in allowed
            ):
                continue
            if row.exclusion:
                exclusions.append(Exclusion(source=row.source, reason=row.exclusion))
            else:
                ids[side][row.source.global_id] = row.ifc_class
    return eligible, ids, exclusions


def _verify_coverage(reply: _Reply, ids, policy: Policy) -> None:
    """Cross-check native index results one row at a time without a Cartesian allocation."""
    for selected, boxes in zip(ids, reply.bounds, strict=True):
        if selected.keys() != boxes.keys() or any(
            any(box[k] > box[k + 3] for k in range(3)) for box in boxes.values()
        ):
            raise ValueError("Incomplete or invalid solid bounds")
    if reply.tested is None:
        return
    remaining = {(pair.left, pair.right) for pair in reply.tested}
    first, second = reply.bounds
    right_ids = list(second)
    right = np.asarray(list(second.values())).reshape(-1, 6)
    margin = max(policy.clearance_m, policy.contact_m) + 1e-7
    for guid, box in first.items():
        low, high = np.asarray(box).reshape(2, 3)
        mask = (right[:, 3:] >= low - margin) & (right[:, :3] <= high + margin)
        for i in np.flatnonzero(mask.all(axis=1)):
            other = right_ids[i]
            if policy.classes and sorted((ids[0][guid], ids[1][other])) != sorted(policy.classes):
                continue
            if (guid, other) not in remaining:
                raise ValueError("Solid worker omitted an eligible candidate")
            remaining.remove((guid, other))
    if remaining:
        raise ValueError("Unexpected solid candidates")


def _resolve(reply, models, ids, policy):
    exclusions = []
    findings: dict[str, Finding] = {}
    for model, selected, failed in zip(models, ids, reply.excluded, strict=True):
        for guid in failed:
            if guid not in selected:
                raise ValueError("Unknown or repeated IFC exclusion")
            del selected[guid]
            exclusions.append(
                Exclusion(
                    source=Locator(kind="ifc", source_sha256=model.source_sha256, global_id=guid),
                    reason="Unavailable or invalid closed solid",
                )
            )
    _verify_coverage(reply, ids, policy)
    for pair in reply.tested or ():
        if pair.left not in ids[0] or pair.right not in ids[1]:
            raise ValueError("Unknown or excluded solid pair")
        if policy.classes and sorted((ids[0][pair.left], ids[1][pair.right])) != sorted(
            policy.classes
        ):
            raise ValueError("Solid pair outside class filter")
        a = Locator(kind="ifc", source_sha256=models[0].source_sha256, global_id=pair.left)
        b = Locator(kind="ifc", source_sha256=models[1].source_sha256, global_id=pair.right)
        finding = classify(pair, a, b, policy)
        if finding.pair_id in findings and findings[finding.pair_id] != finding:
            raise ValueError("Conflicting evidence for repeated solid pair")
        findings[finding.pair_id] = finding
    return exclusions, tuple(findings[key] for key in sorted(findings))


def _evaluate(paths, frame: Federation, policy: Policy) -> SolidReport:
    models = (frame.reference, frame.moving)
    eligible, ids, exclusions = _selection(models, policy)
    results: tuple[Finding, ...] = ()
    reasons: list[str] = []
    version = None
    if not frame.alignment_confirmed:
        reasons.extend(frame.reasons)
    elif not eligible:
        reasons.append("No pairs match the selected scope")
    elif sum(map(len, ids)) > MAX_SOLIDS:
        reasons.append("More than 2000 selected elements. Narrow the class filter")
    elif all(ids):
        reply = _run(paths, models, ids, frame.moving_to_reference_m, policy)
        version = reply.backend
        missing, results = _resolve(reply, models, ids, policy)
        exclusions.extend(missing)
        if reply.tested is None:
            reasons.append("Solid candidate limit exceeded. Narrow the class filter")
        if any(r.violation is None for r in results):
            reasons.append("One or more solid operations failed")
    if exclusions:
        reasons.append("Some selected elements have unavailable solids")
    return SolidReport(
        policy=policy,
        alignment_id=frame.alignment_id,
        alignment_confirmed=frame.alignment_confirmed,
        moving_to_reference_m=frame.moving_to_reference_m,
        reference=models[0],
        moving=models[1],
        ocp_version=version,
        status="review" if reasons else "complete",
        reasons=tuple(reasons),
        exclusions=tuple(exclusions),
        eligible_pairs=eligible,
        filtered_pairs=models[0].eligible * models[1].eligible - eligible,
        pruned_pairs=None if reasons else eligible - len(results),
        results=results,
        violation_count=None if reasons else sum(item.violation is True for item in results),
    )


def check_solids(
    reference: Path,
    moving: Path,
    *,
    transform: Matrix | None = None,
    confirmation: str | None = None,
    policy: Policy | None = None,
) -> SolidReport:
    if find_spec("ifcopenshell") is None or find_spec("OCP") is None:
        raise ValueError("Install the solid backend with pip install 'cad-dxf-agent[bim-solids]'")
    frame = federate(reference, moving, transform=transform, confirmation=confirmation)
    return _evaluate((reference, moving), frame, policy or Policy())
