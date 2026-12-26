"""Reconcile another calculation without replacing a measured rule finding."""

from fractions import Fraction
from pathlib import Path
from unicodedata import normalize

from ..models.engineering_rules import RuleReport
from ..models.hand_check import Comparison, ComparisonStatus, HandCheck, Reconciliation
from .engineering_rules import _evaluate_rule, _rule_number
from .pdf_measure import parse_evidence_json


def blank_check(digest: str, issued: RuleReport) -> dict:
    """Bind the worksheet to the issued revision without pre-filling answers."""
    return {
        "schema_version": 1,
        "packet_sha256": digest,
        "reviewer": "",
        "calculation": "",
        "value": None,
        "unit": issued.measurement.unit,
        "expected": [
            {"rule_id": r.rule_id, "version": r.version, "status": ""} for r in issued.ruleset.rules
        ],
    }


def read_check(path: Path) -> HandCheck:
    return HandCheck.model_validate(
        parse_evidence_json(path.read_bytes(), path.name, parse_float=_rule_number)
    )


def _identity(name: str) -> str:
    return " ".join(normalize("NFKC", name).casefold().split())


def reconcile(digest: str, issued: RuleReport, check: HandCheck) -> Reconciliation:
    if check.packet_sha256 != digest:
        raise ValueError("The hand check identifies another packet.")
    if check.unit != issued.measurement.unit:
        raise ValueError("Hand check and issued measurement units differ.")
    rules = issued.ruleset.rules
    if any(r.reviewer and _identity(r.reviewer) == _identity(check.reviewer) for r in rules):
        raise ValueError("Use a second reviewer distinct from the rule reviewer.")
    expected = {(e.rule_id, e.version): e.status for e in check.expected}
    if len(expected) != len(check.expected) or set(expected) != {
        (r.rule_id, r.version) for r in rules
    }:
        raise ValueError("Supply exactly one observation for every issued rule and version.")
    measured = issued.measurement.value
    delta = None
    if measured is not None and check.value is not None:
        delta = Fraction(str(check.value)) - Fraction(str(measured))
    comparisons = []
    for rule, finding in zip(rules, issued.findings, strict=True):
        stated = expected[rule.rule_id, rule.version]
        status: ComparisonStatus = "unresolved"
        if stated != finding.status:
            status, reason = "disagrees", "The recorded decisions differ."
        elif delta is None or rule.tolerance is None or finding.status == "needs_review":
            reason = "The measurement, observation or rule requires review."
        elif abs(delta) > Fraction(str(rule.tolerance)):
            status, reason = "disagrees", "The hand value is outside the declared tolerance."
        else:
            # Even inside tolerance a different value can cross a decision boundary.
            alternate = issued.measurement.model_copy(update={"value": check.value})
            if _evaluate_rule(rule, issued.ruleset, alternate).status != stated:
                status, reason = "disagrees", "The hand value contradicts its stated decision."
            else:
                status, reason = "agrees", "The values and decisions agree within tolerance."
        comparisons.append(
            Comparison(
                rule_id=rule.rule_id,
                status=status,
                reason=reason,
                difference=float(delta) if delta is not None else None,
            )
        )
    return Reconciliation(
        packet_sha256=digest, issued=issued, hand_check=check, comparisons=tuple(comparisons)
    )
