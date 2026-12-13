"""Compliance rules engine — deterministic regulation-aware validation.

Checks drawings against configurable compliance profiles (ADA, IBC, custom).
Each rule function is deterministic (no LLM) and returns entity-level evidence.

Rules use detected zones for room analysis and INSERT block names to identify
doors and windows.

Public API:
    check_compliance(context, profile="ada") -> ComplianceReport
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable

from cad_dxf_agent.core.family_detector import detect_document_family
from cad_dxf_agent.core.takeoff_engine import DEFAULT_JOIN_MM, takeoff_zone_tolerance
from cad_dxf_agent.core.units import conversion_factor
from cad_dxf_agent.core.zone_detector import detect_zones
from cad_dxf_agent.models.cad_schema import DrawingContext, DrawingUnit, EntityType
from cad_dxf_agent.models.compliance_schema import (
    BUILTIN_PROFILES,
    ComplianceCategory,
    ComplianceFinding,
    ComplianceProfile,
    ComplianceReport,
    ComplianceSeverity,
    ComplianceThresholds,
)
from cad_dxf_agent.models.objective_schema import DocumentFamilyHint
from cad_dxf_agent.models.zone_schema import DetectedZone, ZoneDetectionResult

logger = logging.getLogger(__name__)

_CheckFn = Callable[
    [DrawingContext, ZoneDetectionResult, float | None, ComplianceThresholds],
    list[ComplianceFinding],
]

# --- Block name patterns for door/window detection ---
_DOOR_PATTERNS = re.compile(
    r"door|dr[_\-\s]|entry|exit|gate|swing",
    re.IGNORECASE,
)
_WINDOW_PATTERNS = re.compile(
    r"window|wndw|win[_\-\s]|glazing|glass",
    re.IGNORECASE,
)

_UNSUPPORTED_COMPLIANCE_FAMILIES = {
    DocumentFamilyHint.CIVIL_SITE: "civil/site",
    DocumentFamilyHint.SURVEY_BOUNDARY: "survey/boundary",
}


def check_compliance(
    context: DrawingContext,
    profile: str | ComplianceProfile = "ada",
    *,
    zones: ZoneDetectionResult | None = None,
) -> ComplianceReport:
    """Run compliance checks against a profile.

    Args:
        context: Drawing context with entities.
        profile: Profile name (string) or ComplianceProfile object.
        zones: Optional pre-measured zones in the source coordinate system.

    Returns:
        ComplianceReport with categorized findings and score.
    """
    if isinstance(profile, str):
        prof = BUILTIN_PROFILES.get(profile)
        if prof is None:
            raise ValueError(
                f"Unknown profile: {profile}. Available: {', '.join(BUILTIN_PROFILES)}"
            )
    else:
        prof = profile

    family = detect_document_family(context).family
    family_label = _UNSUPPORTED_COMPLIANCE_FAMILIES.get(family)
    if family_label is not None:
        return _unsupported_family_report(
            prof,
            context,
            family_label,
            zones=zones,
        )

    scale = None
    if prof.threshold_unit == "in":
        model_entities = [e for e in context.entities if e.space == "Model"]
        if len(model_entities) != len(context.entities):
            context = context.model_copy(update={"entities": model_entities})
        reason = None
        if context.metadata.get("pdf_import_scope"):
            reason = (
                "PDF-derived page coordinates require a calibrated viewport for physical checks."
            )
        elif context.drawing_unit == DrawingUnit.UNITLESS:
            reason = "Set the model's DXF $INSUNITS before running physical profile checks."
        if reason:
            return ComplianceReport(
                profile_name=prof.name,
                review_reason=reason,
                entity_count=context.entity_count,
                warning_count=1,
                findings=[
                    ComplianceFinding(
                        rule_id="PROFILE-SCALE-001",
                        category=ComplianceCategory.GENERAL,
                        severity=ComplianceSeverity.WARNING,
                        title="Model scale requires review",
                        description=reason,
                    )
                ],
            )
        scale = conversion_factor(context.drawing_unit, DrawingUnit.INCHES)
        if zones is not None and any(z.space != "Model" for z in zones.zones):
            zones = None  # Recompute warnings and measurements within the selected space.
    if zones is None:
        tolerance = takeoff_zone_tolerance(context, DEFAULT_JOIN_MM if scale is not None else None)
        zones = detect_zones(context, tolerance=tolerance)

    findings: list[ComplianceFinding] = []
    checks_run: list[str] = []

    enabled = set(prof.enabled_categories)
    thresholds = prof.thresholds

    # Run each check if its category is enabled
    for check_fn, category, check_name in _ALL_CHECKS:
        if category in enabled:
            checks_run.append(check_name)
            results = check_fn(context, zones, scale, thresholds)
            findings.extend(results)

    violation_count = sum(1 for f in findings if f.severity == ComplianceSeverity.VIOLATION)
    warning_count = sum(1 for f in findings if f.severity == ComplianceSeverity.WARNING)
    pass_count = sum(1 for f in findings if f.severity == ComplianceSeverity.PASS)

    review_reason = None
    if scale is not None:
        if not findings:
            review_reason = "No eligible model-space features supplied evidence for this profile."
        else:
            reasons = list(zones.warnings)
            if any(f.rule_id == "DOOR-WIDTH-REVIEW" for f in findings):
                reasons.append("Review doors with missing or conflicting width declarations.")
            review_reason = " ".join(reasons) or None
    return ComplianceReport(
        profile_name=prof.name,
        review_reason=review_reason,
        findings=findings,
        checks_run=checks_run,
        violation_count=violation_count,
        warning_count=warning_count,
        pass_count=pass_count,
        zone_count=zones.zone_count,
        entity_count=context.entity_count,
    )


def _unsupported_family_report(
    profile: ComplianceProfile,
    context: DrawingContext,
    family_label: str,
    *,
    zones: ZoneDetectionResult | None,
) -> ComplianceReport:
    """Return an explicit failure instead of applying interior rules blindly."""
    return ComplianceReport(
        profile_name=profile.name,
        findings=[
            ComplianceFinding(
                rule_id="FAMILY-SUPPORT-001",
                category=ComplianceCategory.GENERAL,
                severity=ComplianceSeverity.VIOLATION,
                title=f"Compliance checks unavailable for {family_label} drawing",
                description=(
                    f"Detected a {family_label} document family. "
                    "Building-interior compliance checks were not run because "
                    "this drawing type is not supported by the current rule pack."
                ),
            )
        ],
        checks_run=[],
        violation_count=1,
        zone_count=zones.zone_count if zones is not None else 0,
        entity_count=context.entity_count,
    )


# --- Individual check functions ---


def _check_door_widths(
    context: DrawingContext,
    zones: ZoneDetectionResult,
    scale: float | None,
    thresholds: ComplianceThresholds,
) -> list[ComplianceFinding]:
    """Check door block widths against minimum requirements.

    Detects doors from INSERT blocks with door-related names.
    Physical profiles read numeric door widths declared on the block instance.
    """
    findings: list[ComplianceFinding] = []
    doors = _find_blocks_by_pattern(context, _DOOR_PATTERNS)

    if not doors:
        return findings

    for entity in doors:
        # Try to get door width from block attributes
        if scale is None:
            width = _extract_dimension_from_attributes(entity.attributes)
        else:
            width = _declared_door_width(entity.attributes)
        if width is None:
            if scale is not None:
                findings.append(
                    ComplianceFinding(
                        rule_id="DOOR-WIDTH-REVIEW",
                        category=ComplianceCategory.DOOR,
                        severity=ComplianceSeverity.WARNING,
                        title="Door width requires review",
                        description="Review the declared door width in model units.",
                        entity_handles=[entity.handle],
                    )
                )
            continue
        width *= scale or 1.0
        if _below(width, thresholds.min_door_width, scale):
            findings.append(
                ComplianceFinding(
                    rule_id="DOOR-WIDTH-001",
                    category=ComplianceCategory.DOOR,
                    severity=ComplianceSeverity.VIOLATION,
                    title="Declared door width below minimum",
                    description=(
                        f"Door '{entity.block_name}' has width {width:.1f} "
                        f"but minimum is {thresholds.min_door_width:.1f}"
                    ),
                    code_reference="ADA 404.2.3 / IBC 1010.1.1",
                    entity_handles=[entity.handle],
                    measured_value=width,
                    required_value=thresholds.min_door_width,
                    unit="in" if scale is not None else "drawing_units",
                )
            )
        else:
            findings.append(
                ComplianceFinding(
                    rule_id="DOOR-WIDTH-001",
                    category=ComplianceCategory.DOOR,
                    severity=ComplianceSeverity.PASS,
                    title="Declared door width meets minimum",
                    description=(
                        f"Door '{entity.block_name}' width {width:.1f} "
                        f"meets minimum {thresholds.min_door_width:.1f}"
                    ),
                    entity_handles=[entity.handle],
                    measured_value=width,
                    required_value=thresholds.min_door_width,
                    unit="in" if scale is not None else "drawing_units",
                )
            )

    return findings


def _check_hallway_widths(
    context: DrawingContext,
    zones: ZoneDetectionResult,
    scale: float | None,
    thresholds: ComplianceThresholds,
) -> list[ComplianceFinding]:
    """Check hallway/corridor zones against minimum width requirements.

    Uses zone detection to find hallway-classified zones and checks
    their minimum bounding-box dimension as a width proxy.
    """
    findings: list[ComplianceFinding] = []

    hallways = [z for z in zones.zones if z.inferred_type in ("hallway", "corridor")]

    for zone in hallways:
        min_dim = _zone_min_dimension(zone) * (scale or 1.0)
        if _below(min_dim, thresholds.min_hallway_width, scale):
            findings.append(
                ComplianceFinding(
                    rule_id="CORRIDOR-WIDTH-001",
                    category=ComplianceCategory.CORRIDOR,
                    severity=ComplianceSeverity.VIOLATION,
                    title="Corridor width below minimum",
                    description=(
                        f"Corridor (zone {zone.zone_id[:8]}) has width "
                        f"{min_dim:.1f} but minimum is "
                        f"{thresholds.min_hallway_width:.1f}"
                    ),
                    code_reference="IBC 1020.2 / ADA 403.5.1",
                    zone_id=zone.zone_id,
                    entity_handles=zone.source_handles,
                    measured_value=min_dim,
                    required_value=thresholds.min_hallway_width,
                    unit="in" if scale is not None else "drawing_units",
                )
            )
        else:
            findings.append(
                ComplianceFinding(
                    rule_id="CORRIDOR-WIDTH-001",
                    category=ComplianceCategory.CORRIDOR,
                    severity=ComplianceSeverity.PASS,
                    title="Corridor width meets minimum",
                    description=(
                        f"Corridor (zone {zone.zone_id[:8]}) width "
                        f"{min_dim:.1f} meets minimum "
                        f"{thresholds.min_hallway_width:.1f}"
                    ),
                    zone_id=zone.zone_id,
                    entity_handles=zone.source_handles,
                    measured_value=min_dim,
                    required_value=thresholds.min_hallway_width,
                    unit="in" if scale is not None else "drawing_units",
                )
            )

    return findings


def _check_room_areas(
    context: DrawingContext,
    zones: ZoneDetectionResult,
    scale: float | None,
    thresholds: ComplianceThresholds,
) -> list[ComplianceFinding]:
    """Check habitable room zones against minimum area requirements.

    Maps inferred zone types to minimum area thresholds from the profile.
    """
    findings: list[ComplianceFinding] = []

    habitable_types = {
        "bedroom",
        "living_room",
        "family_room",
        "dining_room",
        "kitchen",
        "office",
        "room",
        "large_room",
    }
    bathroom_types = {"bathroom"}

    for zone in zones.zones:
        area = zone.area * (scale or 1.0) ** 2
        if zone.inferred_type in habitable_types:
            min_area = thresholds.min_habitable_room_area
            if zone.inferred_type == "bedroom":
                min_area = thresholds.min_bedroom_area

            if _below(area, min_area, scale):
                findings.append(
                    ComplianceFinding(
                        rule_id="ROOM-AREA-001",
                        category=ComplianceCategory.ROOM_SIZE,
                        severity=ComplianceSeverity.VIOLATION,
                        title=f"{zone.inferred_type.replace('_', ' ').title()} area below minimum",
                        description=(
                            f"Zone {zone.zone_id[:8]} "
                            f"({zone.inferred_type}) has area {area:.1f} "
                            f"but minimum is {min_area:.1f}"
                        ),
                        code_reference="IBC 1208.1 / IRC R304.1",
                        zone_id=zone.zone_id,
                        entity_handles=zone.source_handles,
                        measured_value=area,
                        required_value=min_area,
                        unit="in²" if scale is not None else "drawing_units²",
                    )
                )
            else:
                findings.append(
                    ComplianceFinding(
                        rule_id="ROOM-AREA-001",
                        category=ComplianceCategory.ROOM_SIZE,
                        severity=ComplianceSeverity.PASS,
                        title=f"{zone.inferred_type.replace('_', ' ').title()} area meets minimum",
                        description=(
                            f"Zone {zone.zone_id[:8]} "
                            f"({zone.inferred_type}) area {area:.1f} "
                            f"meets minimum {min_area:.1f}"
                        ),
                        zone_id=zone.zone_id,
                        entity_handles=zone.source_handles,
                        measured_value=area,
                        required_value=min_area,
                        unit="in²" if scale is not None else "drawing_units²",
                    )
                )

        elif zone.inferred_type in bathroom_types:
            min_area = thresholds.min_bathroom_area
            if _below(area, min_area, scale):
                findings.append(
                    ComplianceFinding(
                        rule_id="ROOM-AREA-002",
                        category=ComplianceCategory.ROOM_SIZE,
                        severity=ComplianceSeverity.WARNING,
                        title="Bathroom area below recommended minimum",
                        description=(
                            f"Zone {zone.zone_id[:8]} (bathroom) has area "
                            f"{area:.1f} but recommended minimum is "
                            f"{min_area:.1f}"
                        ),
                        code_reference="IRC R304",
                        zone_id=zone.zone_id,
                        entity_handles=zone.source_handles,
                        measured_value=area,
                        required_value=min_area,
                        unit="in²" if scale is not None else "drawing_units²",
                    )
                )

    return findings


def _check_egress(
    context: DrawingContext,
    zones: ZoneDetectionResult,
    scale: float | None,
    thresholds: ComplianceThresholds,
) -> list[ComplianceFinding]:
    """Check that habitable rooms have egress (door or window nearby).

    For each habitable zone, searches for door/window blocks within
    a radius proportional to the zone's perimeter.
    """
    findings: list[ComplianceFinding] = []

    habitable_types = {
        "bedroom",
        "living_room",
        "family_room",
        "dining_room",
        "kitchen",
        "office",
        "room",
        "large_room",
    }

    doors = _find_blocks_by_pattern(context, _DOOR_PATTERNS)
    windows = _find_blocks_by_pattern(context, _WINDOW_PATTERNS)
    egress_entities = doors + windows

    for zone in zones.zones:
        if zone.inferred_type not in habitable_types:
            continue

        # Search radius: proportional to zone size
        search_radius = max(zone.perimeter * 0.3, 50.0 / (scale or 1.0))
        opening_handle = None

        for entity in egress_entities:
            if entity.insert_point is None:
                continue
            point = entity.insert_point
            x, y, z = entity.attributes.get("world_insert", (point.x, point.y, point.z))
            if entity.space != zone.space or (z or 0.0) != (zone.centroid.z or 0.0):
                continue
            dx = x - zone.centroid.x
            dy = y - zone.centroid.y
            dist = (dx * dx + dy * dy) ** 0.5
            if dist <= search_radius:
                opening_handle = entity.handle
                break

        radius_unit = "in" if scale is not None else "drawing units"
        radius = search_radius * (scale or 1.0)
        if opening_handle is None:
            findings.append(
                ComplianceFinding(
                    rule_id="EGRESS-001",
                    category=ComplianceCategory.EGRESS,
                    severity=ComplianceSeverity.WARNING,
                    title="Room may lack egress",
                    description=(
                        f"Zone {zone.zone_id[:8]} "
                        f"({zone.inferred_type}) has no door or window "
                        f"detected within {radius:.1f} {radius_unit} of "
                        f"its centroid"
                    ),
                    code_reference="IBC 1030.1 / IRC R310.1",
                    zone_id=zone.zone_id,
                    entity_handles=zone.source_handles,
                )
            )
        else:
            findings.append(
                ComplianceFinding(
                    rule_id="EGRESS-001",
                    category=ComplianceCategory.EGRESS,
                    severity=ComplianceSeverity.PASS,
                    title="Door or window detected near room",
                    description=(
                        f"Zone {zone.zone_id[:8]} "
                        f"({zone.inferred_type}) has door/window "
                        f"within {radius:.1f} {radius_unit}"
                    ),
                    zone_id=zone.zone_id,
                    entity_handles=[*zone.source_handles, opening_handle],
                )
            )

    return findings


def _check_door_count(
    context: DrawingContext,
    zones: ZoneDetectionResult,
    scale: float | None,
    thresholds: ComplianceThresholds,
) -> list[ComplianceFinding]:
    """Check that the drawing has at least one exit door.

    A drawing with rooms but no detected door blocks is a compliance warning.
    """
    findings: list[ComplianceFinding] = []

    if zones.zone_count == 0:
        return findings

    doors = _find_blocks_by_pattern(context, _DOOR_PATTERNS)
    if not doors:
        findings.append(
            ComplianceFinding(
                rule_id="DOOR-COUNT-001",
                category=ComplianceCategory.DOOR,
                severity=ComplianceSeverity.WARNING,
                title="No doors detected in drawing",
                description=(
                    "Drawing has rooms but no door blocks detected. "
                    "Verify door symbols use standard block names "
                    "(DOOR, DR-, ENTRY, EXIT)."
                ),
                code_reference="IBC 1010.1",
            )
        )
    else:
        findings.append(
            ComplianceFinding(
                rule_id="DOOR-COUNT-001",
                category=ComplianceCategory.DOOR,
                severity=ComplianceSeverity.PASS,
                title=f"{len(doors)} door(s) detected",
                description=f"Drawing has {len(doors)} door block(s).",
                entity_handles=[d.handle for d in doors[:10]],
            )
        )

    return findings


def _check_dead_end_corridors(
    context: DrawingContext,
    zones: ZoneDetectionResult,
    scale: float | None,
    thresholds: ComplianceThresholds,
) -> list[ComplianceFinding]:
    """Check corridor zones for excessive length (dead-end risk).

    Uses the max bounding-box dimension as a length proxy.
    """
    findings: list[ComplianceFinding] = []

    hallways = [z for z in zones.zones if z.inferred_type in ("hallway", "corridor")]

    for zone in hallways:
        max_dim = _zone_max_dimension(zone) * (scale or 1.0)
        if _below(thresholds.max_dead_end_corridor_length, max_dim, scale):
            findings.append(
                ComplianceFinding(
                    rule_id="CORRIDOR-LENGTH-001",
                    category=ComplianceCategory.CORRIDOR,
                    severity=ComplianceSeverity.WARNING,
                    title="Corridor may exceed dead-end limit",
                    description=(
                        f"Corridor (zone {zone.zone_id[:8]}) has length "
                        f"{max_dim:.1f} which exceeds dead-end limit of "
                        f"{thresholds.max_dead_end_corridor_length:.1f}"
                    ),
                    code_reference="IBC 1020.4",
                    zone_id=zone.zone_id,
                    entity_handles=zone.source_handles,
                    measured_value=max_dim,
                    required_value=thresholds.max_dead_end_corridor_length,
                    unit="in" if scale is not None else "drawing_units",
                )
            )

    return findings


# --- Check registry ---

# Check registry: list of (function, category, name) tuples
_ALL_CHECKS: list[tuple[_CheckFn, ComplianceCategory, str]] = [
    (_check_door_widths, ComplianceCategory.DOOR, "door_widths"),
    (_check_door_count, ComplianceCategory.DOOR, "door_count"),
    (_check_hallway_widths, ComplianceCategory.CORRIDOR, "hallway_widths"),
    (_check_dead_end_corridors, ComplianceCategory.CORRIDOR, "dead_end_corridors"),
    (_check_room_areas, ComplianceCategory.ROOM_SIZE, "room_areas"),
    (_check_egress, ComplianceCategory.EGRESS, "egress"),
]


# --- Helper functions ---


def _below(value: float, threshold: float, scale: float | None) -> bool:
    """Treat unit conversion roundoff at a physical threshold as equality."""
    return value < threshold and (
        scale is None or not math.isclose(value, threshold, rel_tol=1e-12)
    )


def _find_blocks_by_pattern(context: DrawingContext, pattern: re.Pattern) -> list:
    """Find INSERT entities whose block_name matches a regex pattern."""
    results = []
    for entity in context.entities:
        if entity.entity_type != EntityType.INSERT:
            continue
        if entity.block_name and pattern.search(entity.block_name):
            results.append(entity)
    return results


def _declared_door_width(attributes: dict) -> float | None:
    """Read a numeric size declaration from the instance; block scale is dimensionless."""
    keys = {"clear_width", "door_width", "width", "w", "opening"}
    if any(tag.strip().casefold() in keys for tag in attributes.get("conflicting_attrib_tags", [])):
        return None
    values = [v for k, v in attributes.items() if k.casefold() in keys]
    for tag, attrib in attributes.get("attribs", {}).items():
        if tag.strip().casefold() in keys:
            values.append(attrib.get("text"))
    try:
        widths = {float(v) for v in values}
    except (TypeError, ValueError, OverflowError):
        return None
    if len(widths) != 1:
        return None
    width = widths.pop()
    return width if math.isfinite(width) and width > 0 else None


def _extract_dimension_from_attributes(
    attributes: dict,
) -> float | None:
    """Try to extract a width/dimension from block attributes.

    Looks for common attribute keys like 'width', 'w', 'size'.
    """
    for key in ("width", "w", "WIDTH", "W", "size", "SIZE", "opening"):
        if key in attributes:
            try:
                return float(attributes[key])
            except (TypeError, ValueError):
                continue

    # Check x_scale as a width proxy (common for parameterized door blocks)
    if "x_scale" in attributes:
        try:
            return abs(float(attributes["x_scale"]))
        except (TypeError, ValueError):
            pass

    return None


def _zone_min_dimension(zone: DetectedZone) -> float:
    """Get the minimum bounding-box dimension of a zone."""
    if len(zone.boundary) < 2:
        return 0.0
    xs = [v.x for v in zone.boundary]
    ys = [v.y for v in zone.boundary]
    width = max(xs) - min(xs)
    height = max(ys) - min(ys)
    return min(width, height) if width > 0 and height > 0 else 0.0


def _zone_max_dimension(zone: DetectedZone) -> float:
    """Get the maximum bounding-box dimension of a zone."""
    if len(zone.boundary) < 2:
        return 0.0
    xs = [v.x for v in zone.boundary]
    ys = [v.y for v in zone.boundary]
    width = max(xs) - min(xs)
    height = max(ys) - min(ys)
    return max(width, height)
