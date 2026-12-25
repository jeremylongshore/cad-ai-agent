"""Screen two IFC4 models for box proximity in an explicitly reviewed local frame."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import numpy as np
from rtree import index

from .inventory import (
    Bounds,
    Digest,
    GeometryInventory,
    Identity,
    Locator,
    Matrix,
    _Record,
    geometry_inventory,
)

IDENTITY: Matrix = ((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0))
MAX_CANDIDATES = 10_000
# Include face contact despite sub-micron differences from unit conversion.
BOX_PADDING_M = 1e-7


class Envelope(_Record):
    source: Locator
    ifc_class: str
    name: str | None
    bounds_m: Bounds | None
    exclusion: str | None


class Model(_Record):
    source_sha256: Digest
    project: Identity
    unit: str
    backend_version: str
    elements: tuple[Envelope, ...]
    eligible: int
    bounded: int

    @classmethod
    def from_inventory(cls, report: GeometryInventory) -> Model:
        return cls(
            source_sha256=report.source_sha256,
            project=report.project,
            unit=report.unit,
            backend_version=report.backend_version,
            eligible=report.element_count,
            bounded=sum(mesh.bounds_m is not None for mesh in report.geometry),
            elements=tuple(
                Envelope(
                    source=item.source,
                    ifc_class=item.ifc_class,
                    name=item.name,
                    bounds_m=mesh.bounds_m,
                    exclusion=mesh.exclusion,
                )
                for item, mesh in zip(report.elements, report.geometry, strict=True)
            ),
        )


class Candidate(_Record):
    reference: Locator
    moving: Locator


class Federation(_Record):
    schema_version: Literal[1] = 1
    operation: Literal["ifc.box_candidates"] = "ifc.box_candidates"
    status: Literal["review", "complete"]
    reasons: tuple[str, ...]
    reference: Model
    moving: Model
    bounds_frame: Literal["separate local frames", "reference local frame"]
    moving_to_reference_m: Matrix | None
    alignment_id: Digest | None
    alignment_confirmed: bool
    box_padding_m: float = BOX_PADDING_M
    candidate_count: int | None
    candidates: tuple[Candidate, ...]
    solid_intersections_evaluated: Literal[False] = False


def _rigid(transform: Matrix) -> bool:
    matrix = np.asarray(transform, dtype=float)
    if matrix.shape != (3, 4) or not np.isfinite(matrix).all():
        return False
    rotation = matrix[:, :3]
    return bool(
        np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-10, rtol=0)
        and np.linalg.det(rotation) > 0
    )


def _alignment_id(reference: Model, moving: Model, transform: Matrix) -> str:
    # This identifies the exact preview. Confirmation is an operator decision.
    digest = hashlib.sha256(b"ifc.box_candidates/v1\0")
    for model in (reference, moving):
        digest.update(hashlib.sha256(model.model_dump_json().encode()).digest())
    digest.update(json.dumps([transform, BOX_PADDING_M], allow_nan=False).encode())
    return digest.hexdigest()


def _candidates(reference: Model, moving: Model) -> tuple[Candidate, ...] | None:
    """One-sided padding and a 3D spatial index avoid a materialized cross product."""
    tree = index.Index(properties=index.Property(dimension=3))
    pairs: list[Candidate] = []
    try:
        for i, item in enumerate(moving.elements):
            if item.bounds_m:
                low, high = item.bounds_m
                tree.insert(i, (*low, *high))
        for item in reference.elements:
            if item.bounds_m is None:
                continue
            low, high = item.bounds_m
            query = tuple(x - BOX_PADDING_M for x in low) + tuple(x + BOX_PADDING_M for x in high)
            matches = sorted(tree.intersection(query))
            if len(pairs) + len(matches) > MAX_CANDIDATES:
                return None
            pairs.extend(
                Candidate(reference=item.source, moving=moving.elements[i].source) for i in matches
            )
    finally:
        tree.close()
    return tuple(pairs)


def federate(
    reference: Path,
    moving: Path,
    *,
    transform: Matrix | None = None,
    confirmation: str | None = None,
) -> Federation:
    """Map moving metres into reference metres. Never infer a shared origin."""
    reasons: list[str] = []
    if transform is None:
        reasons.append("Choose a shared frame or supply a moving-to-reference transform")
    elif not _rigid(transform):
        reasons.append("Expected a finite rigid transform without scale, shear or reflection")
        transform = None
    first = Model.from_inventory(geometry_inventory(reference, IDENTITY))
    second = Model.from_inventory(geometry_inventory(moving, transform or IDENTITY))
    key = None
    if first.source_sha256 == second.source_sha256:
        reasons.append("Select two distinct source revisions")
    elif transform is not None:
        key = _alignment_id(first, second, transform)
        if confirmation is None:
            reasons.append("Review both bounds and confirm the alignment ID")
        elif confirmation != key:
            reasons.append("Confirmation differs from the current alignment preview")
    confirmed = key is not None and key == confirmation
    for label, model in (("Reference", first), ("Moving", second)):
        if not model.eligible:
            reasons.append(f"{label} model has no elements")
        elif model.bounded < model.eligible:
            reasons.append(f"{label} model has excluded geometry")
    pairs: tuple[Candidate, ...] = ()
    if confirmed:
        screened = _candidates(first, second)
        if screened is None:
            reasons.append(f"More than {MAX_CANDIDATES} candidates. Narrow the model scope")
        else:
            pairs = screened
    return Federation(
        status="review" if reasons else "complete",
        reasons=tuple(reasons),
        reference=first,
        moving=second,
        bounds_frame="reference local frame" if transform is not None else "separate local frames",
        moving_to_reference_m=transform,
        alignment_id=key,
        alignment_confirmed=confirmed,
        candidate_count=None if reasons else len(pairs),
        candidates=pairs,
    )
