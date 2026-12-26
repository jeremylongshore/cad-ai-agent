"""Opt-in private Chat Completions evidence, isolated from prompts and public traces."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Lock
from typing import Annotated, Literal, Self
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .errors import PlannerTimeoutError, PlannerUsageError

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,255}$")]
Count = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
Category = Literal[
    "input",
    "output",
    "total",
    "cached",
    "cache_write",
    "input_audio",
    "output_audio",
    "reasoning",
    "accepted_prediction",
    "rejected_prediction",
]
Outcome = Literal[
    "in_flight",
    "success",
    "http_error",
    "timeout",
    "transport_error",
    "malformed_reply",
    "invalid_proposal",
    "incomplete",
    "refusal",
    "validation_rejected",
    "usage_exceeded",
]
_FIELDS: dict[str, dict[str, Category]] = {
    "usage": {"prompt_tokens": "input", "completion_tokens": "output", "total_tokens": "total"},
    "prompt_tokens_details": {
        "cached_tokens": "cached",
        "cache_write_tokens": "cache_write",
        "audio_tokens": "input_audio",
    },
    "completion_tokens_details": {
        "reasoning_tokens": "reasoning",
        "audio_tokens": "output_audio",
        "accepted_prediction_tokens": "accepted_prediction",
        "rejected_prediction_tokens": "rejected_prediction",
    },
}


def _counters(raw: object) -> tuple[dict[Category, int], bool]:
    """Retain valid partial counters. Ambiguous or unknown categories prevent pricing."""
    if not isinstance(raw, dict):
        return {}, raw is not None
    counts: dict[Category, int] = {}
    invalid = False
    for group, names in _FIELDS.items():
        values = raw if group == "usage" else raw.get(group)
        if values is None:
            continue
        if not isinstance(values, dict):
            invalid = True
            continue
        for key, value in values.items():
            if group == "usage" and key in ("prompt_tokens_details", "completion_tokens_details"):
                continue
            if key not in names or type(value) is not int or not 0 <= value <= 2**63 - 1:
                invalid = True
            else:
                counts[names[key]] = value
    return counts, invalid


class Attempt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    job: Identifier
    request: Identifier
    parent: Identifier | None
    kind: Literal["initial", "retry", "correction"]
    requested_model: Identifier | None
    actual_model: Identifier | None = None
    provider_request: Identifier | None = None
    completion_id: Identifier | None = None
    started_utc: datetime
    max_output_tokens: Count
    latency_us: Count | None = None
    status: int | None = Field(default=None, ge=100, le=599)
    outcome: Outcome = "in_flight"
    tokens: dict[Category, Count] = Field(default_factory=dict)
    ambiguous: bool = False

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        if self.started_utc.tzinfo is None or self.started_utc.utcoffset() != UTC.utcoffset(None):
            raise ValueError("Attempt timestamps must be UTC.")
        if (self.outcome == "in_flight") != (self.latency_us is None):
            raise ValueError("A completed request must have a measured latency.")
        if self.max_output_tokens == 0:
            raise ValueError("Expected a positive output ceiling.")
        return self


class Ledger(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1] = 1
    provider: Identifier
    attempts: list[Attempt]

    @model_validator(mode="after")
    def check_chain(self) -> Self:
        seen: set[str] = set()
        previous: dict[str, Attempt] = {}
        for row in self.attempts:
            prior = previous.get(row.job)
            if row.request in seen or row.parent != (prior.request if prior else None):
                raise ValueError("Duplicate, missing or reordered request.")
            if row.kind != _kind(prior):
                raise ValueError("Invalid retry or correction link.")
            seen.add(row.request)
            previous[row.job] = row
        return self


def _kind(prior: Attempt | None) -> Literal["initial", "retry", "correction"]:
    if prior is None:
        return "initial"
    return "correction" if prior.outcome == "validation_rejected" else "retry"


class Capture:
    """Snapshots include unfinished requests even when a planner worker outlives its caller."""

    def __init__(self, provider: str):
        self.provider = provider
        self._lock = Lock()
        self._rows: dict[str, Attempt] = {}

    def record(self, row: Attempt) -> None:
        with self._lock:
            self._rows[row.request] = row

    def ledger(self) -> Ledger:
        with self._lock:
            return Ledger(provider=self.provider, attempts=list(self._rows.values())).model_copy(
                deep=True
            )


@dataclass
class _Job:
    id: str
    last: Attempt | None = None


_capture: ContextVar[Capture | None] = ContextVar("chat_capture", default=None)
_job: ContextVar[_Job | None] = ContextVar("chat_job", default=None)


@contextmanager
def capture_attempts(provider: str) -> Iterator[Capture]:
    """Collect calls in this context only. The operator supplies a neutral provider ID."""
    journal = Capture(provider)
    journal.ledger()  # Validate the ID before issuing a request.
    token = _capture.set(journal)
    job_token = _job.set(None)
    try:
        yield journal
    finally:
        _job.reset(job_token)
        _capture.reset(token)


def begin_job() -> None:
    if _capture.get() is not None:
        _job.set(_Job(uuid4().hex))


def mark_rejected() -> None:
    job, journal = _job.get(), _capture.get()
    if journal and job and job.last:
        job.last = job.last.model_copy(update={"outcome": "validation_rejected"})
        journal.record(job.last)


def _identifier(value: object) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,255}", value):
        return value
    return None


def _unique(fields: list[tuple[str, object]]) -> dict:
    if len(dict(fields)) != len(fields):
        raise ValueError("Repeated response field.")
    return dict(fields)


class Call:
    """Never retain the response body, request headers or exception messages."""

    def __init__(self) -> None:
        self.outcome: Outcome = "transport_error"
        self.details: dict = {}

    def received(self, response: httpx.Response) -> None:
        self.outcome = "http_error" if response.status_code != 200 else "malformed_reply"
        self.details["status"] = response.status_code
        self.details["provider_request"] = _identifier(response.headers.get("x-request-id"))
        try:
            data = json.loads(response.content, object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            return
        if not isinstance(data, dict):
            return
        counts, ambiguous = _counters(data.get("usage"))
        self.details.update(
            actual_model=_identifier(data.get("model")),
            completion_id=_identifier(data.get("id")),
            tokens=counts,
            ambiguous=ambiguous,
        )


@contextmanager
def measure_request(model: str, maximum: int) -> Iterator[Call | None]:
    journal = _capture.get()
    if journal is None:
        yield None
        return
    job = _job.get() or _Job(uuid4().hex)
    row = Attempt(
        job=job.id,
        request=uuid4().hex,
        parent=job.last.request if job.last else None,
        kind=_kind(job.last),
        requested_model=_identifier(model),
        started_utc=datetime.now(UTC),
        max_output_tokens=maximum,
    )
    journal.record(row)
    call = Call()
    start = time.monotonic_ns()
    try:
        yield call
    except PlannerTimeoutError:
        call.outcome = "timeout"
        raise
    except PlannerUsageError:
        call.outcome = "usage_exceeded"
        raise
    else:
        call.outcome = "success"
    finally:
        job.last = row.model_copy(
            update={
                **call.details,
                "outcome": call.outcome,
                "latency_us": (time.monotonic_ns() - start) // 1000,
            }
        )
        journal.record(job.last)
