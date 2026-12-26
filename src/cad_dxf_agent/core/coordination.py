"""Build and replay versioned coordination evidence from verified CAD operations."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import cast

from ..models.coordination import (
    Artifact,
    CoordinationResult,
    Coverage,
    Observation,
    PdfSource,
    Placement,
    Policy,
    Scope,
    Unit,
)
from .pdf_measure import (
    AreaMeasurement,
    PathMeasurement,
    measurement_unit,
    parse_evidence_json,
    parse_measurement,
    verified_measurement,
)
from .sheet_manifest import pdf_display_transform


def pdf_result(source: Path, calibration: Path, measurement: Path) -> CoordinationResult:
    """Hash the exact bytes passed to the original measurement reader and replay."""
    report_bytes = measurement.read_bytes()
    scale_bytes = calibration.read_bytes()
    saved = parse_measurement(report_bytes, measurement.name)
    with verified_measurement(saved, source, scale_bytes) as (actual, page):
        crop = page.get_bbox()
        rotation = page.get_rotation()
    a, b, c, d, e, f = pdf_display_transform(crop, rotation)
    unit = measurement_unit(actual)
    scale = actual.calibrations[0].scale(unit)
    placement = Placement(
        source_frame="PDF default user space",
        target_frame="displayed crop, top-left origin",
        matrix=((a, c, 0, e), (b, d, 0, f), (0, 0, 1, 0)),
        unit_scale=scale,
        target_unit=unit,
    )
    if isinstance(actual, AreaMeasurement):
        operation = "pdf.net_area"
        value = actual.physical_area
    else:
        operation = "pdf.path_length" if isinstance(actual, PathMeasurement) else "pdf.length"
        value = actual.physical_length
    return CoordinationResult(
        schema_version=1,
        operation=operation,
        policy=Policy(name="verified PDF trace", version="1", tolerance=0),
        sources=(
            PdfSource(
                kind="pdf",
                source_sha256=actual.frame.source_sha256,
                page=actual.frame.page,
                crop=crop,
                rotation=rotation,
                calibration_sha256=hashlib.sha256(scale_bytes).hexdigest(),
            ),
        ),
        scope=Scope(),
        coverage=Coverage(eligible=1, evaluated=1),
        status="complete",
        value=value,
        unit=cast(Unit, actual.unit),
        evidence=(
            Observation(
                source_index=0,
                description="Recalculated from the saved trace and full calibration",
                transform=placement,
            ),
        ),
        artifacts=(
            Artifact(
                role="verified trace",
                media_type="application/json",
                member="measurement.json",
                sha256=hashlib.sha256(report_bytes).hexdigest(),
                byte_length=len(report_bytes),
                generator="review-pdf-measurement/v1",
            ),
        ),
    )


def verify_pdf_result(
    evidence: Path, source: Path, calibration: Path, measurement: Path
) -> CoordinationResult:
    """Verify the complete result, including source, transform, policy and trace identity."""
    recorded = CoordinationResult.model_validate(
        parse_evidence_json(evidence.read_bytes(), evidence.name)
    )
    actual = pdf_result(source, calibration, measurement)
    if recorded != actual:
        raise ValueError("coordination evidence differs from the recalculated PDF result")
    return actual
