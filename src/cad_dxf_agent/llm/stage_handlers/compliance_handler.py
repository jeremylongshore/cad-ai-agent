"""Stage handler for regulation-aware compliance validation.

Wraps check_compliance() to provide building code validation
as a stage in the VALIDATE pipeline.
"""

from __future__ import annotations

from typing import Any

from cad_dxf_agent.core.compliance_rules import check_compliance
from cad_dxf_agent.models.cad_schema import DrawingContext
from cad_dxf_agent.models.compliance_schema import ComplianceReport
from cad_dxf_agent.models.objective_schema import ObjectiveClassification

from .detect_zones_handler import zones_from_stage_context


class ComplianceHandler:
    """Stage handler that produces a compliance report against a profile."""

    def execute(
        self,
        classification: ObjectiveClassification,
        context: dict[str, Any],
        prompt: str,
    ) -> dict[str, Any]:
        """Run compliance checks and return report data."""
        drawing_context = context.get("drawing_context")
        if drawing_context is None:
            return {
                "compliance_report": None,
                "summary": "No drawing context available for compliance check",
            }

        if not isinstance(drawing_context, DrawingContext):
            drawing_context = DrawingContext(**drawing_context)

        # Generic zone-stage results can span paper layouts and use native join units.
        zones = None if context.get("zone_method") else zones_from_stage_context(context)
        profile = _detect_profile(prompt)
        report = check_compliance(drawing_context, profile=profile, zones=zones)

        return {
            "compliance_report": report.model_dump(),
            "compliance_profile": report.profile_name,
            "compliance_score": report.score,
            "compliance_passed": report.passed,
            "compliance_findings": [f.model_dump() for f in report.findings],
            "compliance_violations": report.violation_count,
            "compliance_warnings": report.warning_count,
            "compliance_checks_run": report.checks_run,
            "summary": _build_summary(report),
        }


def _detect_profile(prompt: str) -> str:
    """Detect compliance profile from prompt keywords.

    Order matters: ADA/accessibility is checked first because it is the
    most stringent profile and should win when the prompt contains keywords
    for multiple profiles (e.g. "check residential accessibility").
    """
    lower = prompt.lower()
    # Most stringent first — ADA wins over residential/commercial
    if "ada" in lower or "accessib" in lower:
        return "ada"
    if "residential" in lower or "irc" in lower:
        return "residential"
    # Default to IBC-2021 (most comprehensive)
    return "ibc-2021"


def _build_summary(report: ComplianceReport) -> str:
    """Build a human-readable summary of compliance results."""
    if not report.checks_run and report.findings:
        return (
            f"Compliance check ({report.profile_name}): NOT RUN — {report.findings[0].description}"
        )

    if report.review_reason:
        return (
            f"Compliance check ({report.profile_name}): {report.violation_count} violation(s). "
            f"{report.review_reason}"
        )

    status = "PASSED" if report.passed else f"FAILED — {report.violation_count} violation(s)"
    warnings = f" with {report.warning_count} warning(s)" if report.warning_count else ""
    score = f". Score: {report.score:.0f}/100."
    return f"Compliance check ({report.profile_name}): {status}{warnings}{score}"
