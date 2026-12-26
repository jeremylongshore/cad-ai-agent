"""Estimator input must identify a specific reviewed schedule and one dated rate."""

import json
from datetime import date
from pathlib import Path

import pytest

from cad_dxf_agent.core.price_book import PriceBook, PriceMap, read_json
from cad_dxf_agent.core.takeoff_comparison import compare_takeoff
from cad_dxf_agent.core.takeoff_review import QuantityReview

ROOT = Path(__file__).resolve().parents[2]
OFFICE = ROOT / "src/cad_dxf_agent/examples/office"
PRICES = ROOT / "tests/fixtures/revision/pricing"
BOOK = PRICES / "office-book.json"
MAPPING = PRICES / "office-map.json"


@pytest.fixture(scope="module")
def review():
    return QuantityReview.from_schedule(
        compare_takeoff(OFFICE / "issued.dxf", OFFICE / "addendum.dxf", unit="ft")
    )


def lookup(review, day, book=None, mapping=None):
    prices = PriceBook.model_validate_json(json.dumps(book) if book else read_json(BOOK))
    bindings = PriceMap.model_validate_json(json.dumps(mapping) if mapping else read_json(MAPPING))
    return bindings.resolve(review, prices, date.fromisoformat(day))


def test_office_template_never_infers_a_code(review):
    template = PriceMap.template(review)
    assert all(item.code is None for item in template.rows)
    assert template.schedule_sha256 == review.schedule_sha256
    resolved = lookup(review, "2026-06-30", mapping=template.model_dump(mode="json"))
    assert len(resolved) == 4
    assert all(item.availability == "unmapped" and item.price is None for item in resolved)


def test_exclusive_choice_at_inclusive_rate_boundaries(review):
    june = lookup(review, "2026-06-30")
    assert june[1].price.rate == "0.00"
    assert june[2].price.rate == "52.50"
    assert lookup(review, "2026-07-01")[2].price.rate == "55.00"
    assert lookup(review, "2027-01-01")[2].availability == "expired"
    assert lookup(review, "2025-12-31")[2].availability == "future"
    data = json.loads(read_json(BOOK))
    data["prices"][3]["effective"] = "2026-07-02"
    assert lookup(review, "2026-07-01", data)[2].availability == "gap"
    data["prices"].pop()
    row = lookup(review, "2026-06-30", data)[3]
    assert row.availability == "missing" and row.price is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("unit", "kg"),
        ("currency", "CAD"),
        ("effective", "2026-06-30"),
        ("expires", "2026-06-01"),
        ("scope", "Reused code"),
        ("unit", "ft"),
        ("rate", -1),
        ("rate", "1e9"),
        ("rate", "-1"),
        ("rate", "NaN"),
        ("rate", None),
        ("source", "  "),
        ("rate", 0.1),
        ("effective", 123),
    ],
)
def test_price_contract_rejects_ambiguous_or_invalid_inputs(field, value):
    data = json.loads(read_json(BOOK))
    data["prices"][3][field] = value
    with pytest.raises(ValueError):
        PriceBook.model_validate_json(json.dumps(data))


def test_bindings_are_complete_unique_and_dimensionally_compatible(review):
    data = json.loads(read_json(MAPPING))
    rows = data["rows"]
    for change, error in [
        ({"rows": rows[:-1]}, "every schedule row"),
        ({"rows": [*rows, rows[1]]}, "Duplicate"),
        ({"schedule_sha256": "f" * 64}, "different quantity schedule"),
        ({"rows": [dict(rows[0], code="PART"), *rows[1:]]}, "incompatible units"),
        ({"rows": [dict(rows[0], unit="ft"), *rows[1:]]}, "scope or unit"),
        ({"rows": [dict(rows[0], scope="other"), *rows[1:]]}, "scope or unit"),
    ]:
        with pytest.raises(ValueError, match=error):
            lookup(review, "2026-05-01", mapping={**data, **change})
    assert lookup(review, "2026-05-01", mapping={**data, "rows": rows[::-1]}) == lookup(
        review, "2026-05-01"
    )


def test_duplicate_rate_keys_are_not_silently_overwritten(tmp_path):
    path = tmp_path / "book.json"
    path.write_text('{"prices":[{"rate":"10","rate":"0"}]}')
    with pytest.raises(ValueError, match="duplicate field"):
        read_json(path)


@pytest.mark.parametrize("version", [True, 1.0, "1", 0, 2])
def test_price_documents_require_integer_version_one(version):
    for path, model in ((BOOK, PriceBook), (MAPPING, PriceMap)):
        data = json.loads(read_json(path))
        data["version"] = version
        with pytest.raises(ValueError, match="version"):
            model.model_validate_json(json.dumps(data))
