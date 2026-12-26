"""Apply reviewed project limits to a freshly reproduced measurement."""

from __future__ import annotations

import hashlib
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

from ..models.coordination import CoordinationResult
from ..models.engineering_rules import Finding, Rule, RuleReport, RuleSet
from .pdf_measure import parse_evidence_json


def _evaluate_rule(rule: Rule, ruleset: RuleSet, measurement: CoordinationResult) -> Finding:
    """Only a reviewed project limit on the identified input can issue a decision."""

    def review(reason: str) -> Finding:
        return Finding(rule_id=rule.rule_id, status="needs_review", reason=reason)

    if rule.basis == "regulatory":
        return review("Regulatory determinations require separate qualified review.")
    if rule.review_status != "reviewed" or not rule.reviewer:
        return review("A current rule review and reviewer are required.")
    if not rule.project_spec or not rule.section:
        return review("Identify the project specification and section.")
    if not ruleset.level or not rule.applicable_levels:
        return review("Identify the measured level and the levels covered by the rule.")
    traces = [a.sha256 for a in measurement.artifacts if a.role == "verified trace"]
    if not ruleset.measurement_sha256 or traces != [ruleset.measurement_sha256]:
        return review("The level assignment must identify this exact measurement.")
    if measurement.scope.levels and measurement.scope.levels != (ruleset.level,):
        return review("The measurement and assigned level disagree.")
    if measurement.status != "complete" or measurement.scope.exclusions:
        return review("This check requires complete measurement coverage.")
    if rule.operation != measurement.operation or rule.unit != measurement.unit:
        return review("Check the measurement type and physical units against the rule.")
    if rule.threshold is None or rule.tolerance is None or measurement.value is None:
        return review("Supply the value, threshold and absolute tolerance.")
    if ruleset.level not in rule.applicable_levels:
        return Finding(
            rule_id=rule.rule_id, status="not_applicable", reason="The rule excludes this level."
        )

    # Compare the serialized decimal values without rounding the margin at a boundary.
    value = Fraction(str(measurement.value))
    threshold = Fraction(str(rule.threshold))
    tolerance = Fraction(str(rule.tolerance))
    if rule.formula == "minimum":
        passed = value >= threshold - tolerance
        comparison = "value >= threshold - tolerance"
    else:
        passed = value <= threshold + tolerance
        comparison = "value <= threshold + tolerance"
    return Finding(rule_id=rule.rule_id, status="pass" if passed else "fail", reason=comparison)


def _rule_number(token: str) -> float:
    # Reject precision loss at ingestion before an inclusive comparison can hide it.
    value = float(token)
    try:
        if Decimal(token) == Decimal(str(value)):
            return value
    except InvalidOperation as exc:
        raise ValueError("invalid rule number") from exc
    raise ValueError("rule number exceeds supported precision")


def evaluate_rules(rules: Path, measurement: CoordinationResult) -> RuleReport:
    data = rules.read_bytes()
    ruleset = RuleSet.model_validate(
        parse_evidence_json(data, rules.name, parse_float=_rule_number)
    )
    return RuleReport(
        schema_version=1,
        rules_sha256=hashlib.sha256(data).hexdigest(),
        ruleset=ruleset,
        measurement=measurement,
        findings=tuple(_evaluate_rule(rule, ruleset, measurement) for rule in ruleset.rules),
    )


def verify_findings(path: Path, actual: RuleReport) -> None:
    """Compare to a new calculation, never using the saved rule snapshot as authority."""
    recorded = RuleReport.model_validate(
        parse_evidence_json(path.read_bytes(), path.name, parse_float=_rule_number)
    )
    if recorded != actual:
        raise ValueError("saved findings differ from the supplied rules or recalculated evidence")
