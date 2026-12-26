"""Synthetic billing contracts. Never use a live endpoint or real tariff."""

import hashlib
import json
from pathlib import Path

import pytest
from scripts.price_edit_run import main

ROOT = Path(__file__).resolve().parents[1] / "fixtures/eval/meter"


@pytest.fixture
def trial(tmp_path):
    for name in ("attempts", "rates", "reservation"):
        (tmp_path / name).write_bytes((ROOT / f"{name}.json").read_bytes())
    return tmp_path


def change(path, mutator):
    data = json.loads(path.read_bytes())
    mutator(data)
    path.write_text(json.dumps(data))


def run(root, capsys, expected=0, *extra, pin=None):
    digest = hashlib.sha256((root / "rates").read_bytes()).hexdigest()
    args = [
        "--ledger",
        str(root / "attempts"),
        "--rates",
        str(root / "rates"),
        "--expect-rates-sha256",
        digest if pin is None else pin,
        "--reserve",
        str(root / "reservation"),
        *map(str, extra),
    ]
    status = main(args)
    raw = capsys.readouterr().out
    assert status == expected, raw
    assert not any(
        value in raw
        for value in (
            str(root),
            "seeded-edit",
            "snapshot-A",
            "alias",
            "reply-b",
            "provider-a",
            "rate card A",
            digest,
        )
    )
    return json.loads(raw)


def test_receipt_replay_and_discounted_cache_once(trial, capsys):
    path = trial / "receipt"
    report = run(trial, capsys, 0, "--receipt", path)
    assert run(trial, capsys, 0, "--verify", path) == report
    assert report["basis"] == "estimate"
    assert report["requests"] == report["priced"] == 3
    # Two billed responses at (40*2 + 60*0.5 + 6*10 + 4*15) * 90% microdollars.
    assert [r["estimated_usd"] for r in report["rows"]] == ["0", "0.000207", "0.000207"]
    assert report["estimated_usd"] == "0.000414"
    assert report["reservation"] == dict(
        allowed=True, reason="fits", calls=4, upper_bound_usd="0.0126", cap_usd="0.013014"
    )
    original = path.read_bytes()
    run(trial, capsys, 2, "--receipt", path)
    assert path.read_bytes() == original
    change(path, lambda obj: obj["report"]["reservation"].update(allowed=1))
    run(trial, capsys, 2, "--verify", path)


@pytest.mark.parametrize("name", ["attempts", "rates", "reservation"])
def test_bind_original_bytes_including_nonprice_fields(trial, capsys, name):
    path = trial / "receipt"
    run(trial, capsys, 0, "--receipt", path)
    with (trial / name).open("ab") as stream:
        stream.write(b" ")
    run(trial, capsys, 2, "--verify", path)


@pytest.mark.parametrize("cap", ["0", "0.0130139999999999", "0.0126"])
def test_stop_before_an_unaffordable_retry_or_correction(trial, capsys, cap):
    change(trial / "reservation", lambda obj: obj.update(cap_usd=cap))
    result = run(trial, capsys, 1)
    assert not result["reservation"]["allowed"] and result["reservation"]["reason"] == "cap"
    assert result["estimated_usd"] == "0.000414"


@pytest.mark.parametrize(
    "patch,reason",
    [
        ({"actual_model": None}, "unknown_model"),
        ({"actual_model": "alias"}, "unknown_rate"),
        ({"started_utc": "2027-01-01T00:00:00Z"}, "unknown_rate"),
        ({"tokens": {}}, "missing_usage"),
        ({"tokens": {"output": 0}}, "missing_usage"),
        ({"tokens": {"input": 100, "output": 0}}, "missing_breakdown"),
        ({"tokens": {"input": 0, "output": 101}}, "inconsistent_usage"),
        ({"tokens": {"input": 1, "cached": 2, "output": 0}}, "inconsistent_usage"),
        ({"tokens": {"input": 0, "output": 0, "total": 1}}, "inconsistent_usage"),
        ({"ambiguous": True}, "ambiguous_usage"),
        ({"outcome": "in_flight", "latency_us": None}, "in_flight"),
        ({"outcome": "usage_exceeded"}, "usage_exceeded"),
    ],
)
def test_unknown_history_prevents_reservation(trial, capsys, patch, reason):
    change(trial / "attempts", lambda obj: obj["attempts"][-1].update(patch))
    result = run(trial, capsys, 1)
    assert result["rows"][-1]["pricing"] == reason
    assert result["estimated_usd"] is None and result["known_subtotal_usd"] == "0.000207"
    assert result["priced"] == 2 and result["unknown"] == 1
    assert result["reservation"]["reason"] == "unknown_spend"
    assert not result["reservation"]["allowed"]


@pytest.mark.parametrize(
    "patch",
    [
        {"discount_bps": 10001},
        {"discount_bps": True},
        {"effective": "2027-01-01"},
        {"usd_per_million": {"input": "-0.03"}},
        {"usd_per_million": {"output": "1.0000001"}},
        {"usd_per_million": {"total": "1"}},
        {"usd_per_million": {"cached": 1}},
        {"usd_per_million": {"unpriced": "0"}},
        {"source": " "},
    ],
)
def test_bad_rates(trial, capsys, patch):
    change(trial / "rates", lambda obj: obj["rates"][0].update(patch))
    run(trial, capsys, 2)


def test_require_exact_pin_period_and_provider(trial, capsys):
    run(trial, capsys, 2, pin="a" * 64)
    change(trial / "rates", lambda obj: obj["rates"].append(dict(obj["rates"][0])))
    run(trial, capsys, 2)
    change(
        trial / "rates",
        lambda obj: obj["rates"][1].update(effective="2027-01-01", until="2028-01-01"),
    )
    assert run(trial, capsys)["priced"] == 3
    change(trial / "attempts", lambda obj: obj.update(provider="elsewhere"))
    result = run(trial, capsys, 1)
    assert result["priced"] == 0 and result["reservation"]["reason"] == "unknown_rate"


@pytest.mark.parametrize("field", ["input", "output"])
def test_absent_rate_never_becomes_zero(trial, capsys, field):
    change(trial / "rates", lambda obj: obj["rates"][0]["usd_per_million"].pop(field))
    result = run(trial, capsys, 1)
    assert result["priced"] == 0 and result["reservation"]["reason"] == "unknown_rate"


@pytest.mark.parametrize(
    "field", ["attempts", "validation_turns", "input_ceiling", "output_ceiling"]
)
def test_unbounded_attempts_refused(trial, capsys, field):
    change(trial / "reservation", lambda obj: obj.pop(field))
    run(trial, capsys, 2)


def test_first_edit_and_smallest_supported_discount(trial, capsys):
    change(trial / "attempts", lambda obj: obj.update(attempts=[]))
    change(
        trial / "rates",
        lambda obj: obj["rates"][0].update(
            usd_per_million={"input": "0", "output": "0.000001"}, discount_bps=9999
        ),
    )
    change(
        trial / "reservation",
        lambda obj: obj.update(
            cap_usd="0.0000000000000001", attempts=1, validation_turns=1, output_ceiling=1
        ),
    )
    result = run(trial, capsys)
    assert result["estimated_usd"] == "0"
    assert result["reservation"]["upper_bound_usd"] == "0.0000000000000001"


@pytest.mark.parametrize(
    "patch",
    [
        {"request": "a"},
        {"parent": "a"},
        {"kind": "initial"},
        {"latency_us": -1},
        {"tokens": {"input": True}},
        {"started_utc": "2026-01-01T00:00:00"},
    ],
)
def test_no_ambiguous_or_invalid_attempts(trial, capsys, patch):
    change(trial / "attempts", lambda obj: obj["attempts"][2].update(patch))
    run(trial, capsys, 2)


def test_duplicate_json_fields_never_win(trial, capsys):
    path = trial / "rates"
    path.write_text(path.read_text().replace('"input":', '"input":"0", "input":'))
    run(trial, capsys, 2)
