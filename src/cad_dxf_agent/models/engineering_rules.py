"""Versioned inputs and findings for a single measured condition."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .coordination import CoordinationResult, Digest, Number, Text, Unit


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Rule(_Record):
    """Missing review evidence is representable, so drafts can be examined."""

    rule_id: Text
    version: Text
    basis: Literal["project", "regulatory"]
    project_spec: Text | None = None
    jurisdiction: Text | None = None
    section: Text | None = None
    review_status: Literal["draft", "reviewed", "withdrawn"]
    reviewer: Text | None = None
    applicable_levels: tuple[Text, ...] = ()
    operation: Text
    unit: Unit | None = None
    formula: Literal["minimum", "maximum"]
    threshold: Number | None = None
    tolerance: Annotated[Number, Field(ge=0)] | None = None

    @field_validator("threshold", "tolerance", mode="before")
    @classmethod
    def exact_integer(cls, value: object) -> object:
        if isinstance(value, int) and abs(value) > 2**53:
            raise ValueError("rule integer exceeds supported precision")
        return value


class RuleSet(_Record):
    """The level assignment belongs to the reviewed trace, never the whole drawing."""

    schema_version: Annotated[int, Field(strict=True, ge=1, le=1)]
    measurement_sha256: Digest | None = None
    level: Text | None = None
    rules: Annotated[tuple[Rule, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def unique_rules(self) -> Self:
        if len({rule.rule_id for rule in self.rules}) != len(self.rules):
            raise ValueError("use one version per rule ID")
        return self


class Finding(_Record):
    rule_id: Text
    status: Literal["pass", "fail", "needs_review", "not_applicable"]
    reason: Text


class RuleReport(_Record):
    schema_version: Annotated[int, Field(strict=True, ge=1, le=1)]
    rules_sha256: Digest
    ruleset: RuleSet
    measurement: CoordinationResult
    findings: tuple[Finding, ...]
