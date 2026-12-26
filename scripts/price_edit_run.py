"""Estimate recorded chat costs and test a worst-case edit reservation offline."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator
from scripts.check_revision_corpus import Digest, Record, Text, freeze, unique_fields

from cad_dxf_agent.llm.attempts import Attempt, Category, Identifier, Ledger

# USD per million at six decimal places gives picodollars per token.
# Retain four more places for contractual basis-point discounts without rounding.
_SCALE = 10**16
Price = Annotated[str, Field(pattern=r"^[0-9]{1,12}(\.[0-9]{1,6})?$")]
Amount = Annotated[str, Field(pattern=r"^[0-9]{1,12}(\.[0-9]{1,16})?$")]
Limit = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
_GROUPS: dict[Category, tuple[Category, ...]] = {
    "input": ("cached", "cache_write", "input_audio"),
    "output": ("reasoning", "output_audio", "accepted_prediction", "rejected_prediction"),
}


def _scaled(value: str, places: int) -> int:
    whole, _, fraction = value.partition(".")
    return int(whole) * int(10**places) + int(fraction.ljust(places, "0"))


def usd(value: int) -> str:
    whole, fraction = divmod(value, _SCALE)
    return f"{whole}.{fraction:016d}".rstrip("0").rstrip(".")


class Rate(Record):
    provider: Identifier
    model: Identifier
    source: Text
    effective: date = Field(strict=True)
    until: date = Field(strict=True)
    usd_per_million: dict[Category, Price]
    discount_bps: int = Field(default=0, strict=True, ge=0, le=10000)

    @model_validator(mode="after")
    def check_terms(self) -> Self:
        if self.effective >= self.until or "total" in self.usd_per_million:
            raise ValueError("Invalid price period or aggregate category.")
        return self

    def prices(self) -> dict[Category, int]:
        return {
            key: _scaled(value, 6) * (10000 - self.discount_bps)
            for key, value in self.usd_per_million.items()
        }


class RateBook(Record):
    version: Literal[1]
    rates: list[Rate]

    @model_validator(mode="after")
    def unambiguous(self) -> Self:
        ends: dict[tuple[str, str], date] = {}
        for rate in sorted(self.rates, key=lambda row: row.effective):
            key = rate.provider, rate.model
            if key in ends and rate.effective < ends[key]:
                raise ValueError("Overlapping prices for the same provider and snapshot.")
            ends[key] = rate.until
        return self

    def find(self, provider: str, model: str | None, when: date) -> Rate | None:
        for rate in self.rates:
            if (rate.provider, rate.model) == (
                provider,
                model,
            ) and rate.effective <= when < rate.until:
                return rate
        return None


class Reservation(Record):
    model: Identifier
    on: date = Field(strict=True)
    cap_usd: Amount
    input_ceiling: Limit
    output_ceiling: Limit
    attempts: Limit
    validation_turns: Limit


class Receipt(Record):
    version: Literal[1] = 1
    ledger_sha256: Digest
    rates_sha256: Digest
    reservation_sha256: Digest | None
    report: dict


def charge(row: Attempt, rate: Rate | None) -> tuple[int | None, str]:
    if row.outcome in ("in_flight", "usage_exceeded"):
        return None, row.outcome
    if not row.actual_model:
        return None, "unknown_model"
    if not rate:
        return None, "unknown_rate"
    prices = rate.prices()
    counts = row.tokens
    if row.ambiguous:
        return None, "ambiguous_usage"
    if not _GROUPS.keys() <= counts.keys():
        return None, "missing_usage"
    if not _GROUPS.keys() <= prices.keys():
        return None, "missing_price"
    if counts["output"] > row.max_output_tokens or (
        "total" in counts and counts["input"] + counts["output"] != counts["total"]
    ):
        return None, "inconsistent_usage"

    amount = 0
    for category, details in _GROUPS.items():
        # In this tariff contract each separately priced subset belongs to its
        # parent total. Never add the subset on top of the full parent charge.
        total = counts[category]
        base = prices[category]
        remaining = total
        for name in details:
            if counts.get(name, 0) > total:
                return None, "inconsistent_usage"
            unit = prices.get(name, base)
            if unit == base:
                continue
            if name not in counts and total:
                return None, "missing_breakdown"
            count = counts.get(name, 0)
            remaining -= count
            amount += count * unit
        if remaining < 0:
            return None, "inconsistent_usage"
        amount += remaining * base
    return amount, "estimated"


def reserve(provider: str, terms: RateBook, request: Reservation, spent: int | None) -> dict:
    rate = terms.find(provider, request.model, request.on)
    if rate is None or not _GROUPS.keys() <= rate.usd_per_million.keys():
        return {"allowed": False, "reason": "unknown_rate"}
    prices = rate.prices()
    ceilings = {"input": request.input_ceiling, "output": request.output_ceiling}
    worst = sum(
        ceilings[category] * max(prices.get(key, 0) for key in (category, *details))
        for category, details in _GROUPS.items()
    )
    calls = request.attempts * request.validation_turns
    bound = worst * calls
    limit = _scaled(request.cap_usd, 16)
    allowed = spent is not None and limit > 0 and spent + bound <= limit
    return {
        "allowed": allowed,
        "reason": "unknown_spend" if spent is None else ("fits" if allowed else "cap"),
        "calls": calls,
        "upper_bound_usd": usd(bound),
        "cap_usd": usd(limit),
    }


def estimate(ledger: Ledger, book: RateBook, request: Reservation | None = None) -> dict:
    total = 0
    unknown = 0
    rows = []
    outcomes: Counter[str] = Counter()
    for row in ledger.attempts:
        rate = book.find(ledger.provider, row.actual_model, row.started_utc.date())
        cost, reason = charge(row, rate)
        outcomes[row.outcome] += 1
        if cost is None:
            unknown += 1
        else:
            total += cost
        rows.append(
            {
                "kind": row.kind,
                "outcome": row.outcome,
                "latency_us": row.latency_us,
                "pricing": reason,
                "estimated_usd": usd(cost) if cost is not None else None,
            }
        )
    report = {
        "basis": "estimate",
        "requests": len(rows),
        "outcomes": dict(outcomes),
        "priced": len(rows) - unknown,
        "unknown": unknown,
        "known_subtotal_usd": usd(total),
        "estimated_usd": None if unknown else usd(total),
        "rows": rows,
    }
    if request:
        report["reservation"] = reserve(ledger.provider, book, request, None if unknown else total)
    return report


def _read(path: Path, model, pin: str | None = None):
    raw = path.read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    if pin is not None and pin != actual:
        raise ValueError("Changed price table.")
    json.loads(raw, object_pairs_hook=unique_fields)
    return model.model_validate_json(raw), actual


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--rates", type=Path, required=True)
    parser.add_argument("--expect-rates-sha256", required=True)
    parser.add_argument("--reserve", type=Path, help="Test the next edit against a trial ceiling")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--receipt", type=Path, help="Write a new private receipt")
    output.add_argument("--verify", type=Path, help="Reproduce a private receipt")
    args = parser.parse_args(argv)
    try:
        book, rates_hash = _read(args.rates, RateBook, args.expect_rates_sha256)
        ledger, ledger_hash = _read(args.ledger, Ledger)
        request, request_hash = _read(args.reserve, Reservation) if args.reserve else (None, None)
        report = estimate(ledger, book, request)
        evidence = Receipt(
            ledger_sha256=ledger_hash,
            rates_sha256=rates_hash,
            reservation_sha256=request_hash,
            report=report,
        )
        if args.receipt:
            freeze(evidence, args.receipt)
        if args.verify:
            saved = json.loads(args.verify.read_bytes(), object_pairs_hook=unique_fields)
            if json.dumps(saved, sort_keys=True) != json.dumps(
                evidence.model_dump(), sort_keys=True
            ):
                raise ValueError("Receipt differs from replay.")
    except (OSError, ValueError, RecursionError):
        print(
            json.dumps(
                {"status": "invalid", "error": "Check ledger, dated rates, limits and receipt."}
            )
        )
        return 2
    print(json.dumps(report, indent=2))
    return int(bool(report["unknown"]) or bool(request and not report["reservation"]["allowed"]))


if __name__ == "__main__":
    raise SystemExit(main())
