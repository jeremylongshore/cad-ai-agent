"""A second reader's observations remain separate from the issued project findings."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .coordination import Digest, Number, Text, Unit
from .engineering_rules import RuleReport


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Expected(_Record):
    rule_id: Text
    version: Text
    status: Literal["pass", "fail", "needs_review", "not_applicable"]


class HandCheck(_Record):
    schema_version: Annotated[int, Field(strict=True, ge=1, le=1)]
    packet_sha256: Digest
    reviewer: Text
    calculation: Text
    value: Number | None
    unit: Unit
    expected: tuple[Expected, ...]

    @field_validator("value", mode="before")
    @classmethod
    def precise_integer(cls, value: object) -> object:
        if isinstance(value, int) and abs(value) > 2**53:
            raise ValueError("hand value exceeds supported precision")
        return value


ComparisonStatus = Literal["agrees", "disagrees", "unresolved"]


class Comparison(_Record):
    rule_id: Text
    status: ComparisonStatus
    reason: Text
    difference: Number | None


class Reconciliation(_Record):
    schema_version: Literal[1] = 1
    packet_sha256: Digest
    issued: RuleReport
    hand_check: HandCheck
    comparisons: tuple[Comparison, ...]
    limitation: Literal[
        "Identity and professional qualifications require separate verification."
    ] = "Identity and professional qualifications require separate verification."
