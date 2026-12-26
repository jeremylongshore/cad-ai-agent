"""Reproduce signed costs from reviewed quantities and both native drawings."""

from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path
from zipfile import ZipFile

import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.cli.takeoff_exports import export_review_packet
from cad_dxf_agent.core.price_book import PriceBook, PriceMap, read_json
from cad_dxf_agent.core.priced_takeoff import Amounts, Estimate, PricingPolicy, price_takeoff
from cad_dxf_agent.core.takeoff_comparison import compare_takeoff
from cad_dxf_agent.core.takeoff_review import QuantityReview, ReviewAction

ROOT = Path(__file__).resolve().parents[2]
OFFICE = ROOT / "src/cad_dxf_agent/examples/office"
BEFORE, AFTER = OFFICE / "issued.dxf", OFFICE / "addendum.dxf"
RATES = ROOT / "tests/fixtures/revision/pricing"
BOOK, MAP = RATES / "office-book.json", RATES / "office-map.json"
SOURCE = ["--before", BEFORE, "--after", AFTER]
INPUTS = ["--book", BOOK, "--mapping", MAP, "--as-of", "2026-06-30"]


@pytest.fixture(scope="module")
def reviewed():
    review = QuantityReview.from_schedule(compare_takeoff(BEFORE, AFTER, unit="ft"))
    for row in review.schedule.rows:
        review = review.record(ReviewAction(row_id=row.row_id, decision="accepted", reviewer="QS"))
    return review


def estimate(review, *, book=None, day=date(2026, 6, 30), **options):
    prices = book or PriceBook.model_validate_json(read_json(BOOK))
    mapping = PriceMap.model_validate_json(read_json(MAP))
    return price_takeoff(review, prices, mapping, PricingPolicy(as_of=day, **options))


def run(*args):
    return main(["price-takeoff", *map(str, args)])


def test_office_estimate_is_signed_and_independent_of_ambient_rounding(reviewed):
    with localcontext() as context:
        context.prec = 3
        report = estimate(reviewed)
    assert report.currency == "USD" and report.region == "Fictional office example"
    assert "Synthetic second-half quote" not in report.model_dump_json()
    assert "Synthetic first-half quote" in report.model_dump_json()
    assert report.status == "complete" and report.unpriced_rows == 0
    assert (
        report.total == report.priced_subtotal == Amounts.pair(Decimal("1280"), Decimal("1640.04"))
    )
    assert report.lines[1].extension.amount.delta == 0
    partition = report.lines[2]
    assert partition.rate.binding.row_id == reviewed.schedule.rows[2].row_id
    assert partition.reviewed_quantity.delta == 20
    assert partition.extension.rate_quantity.delta == Decimal("6.096")
    assert partition.extension.base.delta == Decimal("320.04")
    assert report.review.schedule.rows[2].after_items
    assert estimate(reviewed, day=date(2026, 7, 1)).total.delta == Decimal("375.28")


def test_corrected_credit_waste_and_markup_never_change_measured_quantities(reviewed):
    row = reviewed.schedule.rows[3]
    changed = reviewed.record(
        ReviewAction(
            row_id=row.row_id,
            decision="corrected",
            reviewer="QS",
            before=3,
            after=1,
            note="Exclude the owner-furnished outlets",
        )
    )
    line = estimate(changed, waste_percent="10", markup_percent="15").lines[3]
    assert line.extension.base.delta == -80
    assert line.extension.waste_allowance.delta == -8
    assert line.extension.markup.delta == Decimal("-13.20")
    assert line.extension.amount.delta == Decimal("-101.20")
    assert line.reviewed_quantity.delta == -2
    assert row.delta == 1


def test_area_conversion_and_half_cent_rounding_before_subtraction(reviewed):
    data = read_json(BOOK).replace('"sq_ft"', '"sq_m"').replace('"40.00"', '"0.005"')
    report = estimate(reviewed, book=PriceBook.model_validate_json(data))
    floor = report.lines[0].extension
    assert floor.rate_quantity.revised == Decimal("55.741824")
    assert floor.base.revised == Decimal("111.48")
    assert report.lines[3].extension.amount == Amounts.pair(Decimal("0.01"), Decimal("0.02"))
    data = data.replace('"0.005"', '"0.002"')
    # 2 x 0.002 rounds to zero and 3 x 0.002 rounds to one cent.
    rounded = estimate(reviewed, book=PriceBook.model_validate_json(data))
    assert rounded.lines[3].extension.amount.delta == Decimal("0.01")
    assert rounded.total.delta == Decimal("320.05")


def test_withhold_total_for_unpriced_unreviewed_or_incomplete_coverage(reviewed):
    pending = estimate(QuantityReview.from_schedule(reviewed.schedule))
    assert pending.total is None and pending.priced_subtotal is None
    assert pending.unpriced_rows == 4
    expired = estimate(reviewed, day=date(2027, 1, 1))
    assert expired.status == "incomplete" and expired.total is None
    assert expired.lines[2].rate.availability == "expired"
    assert expired.lines[2].extension is None and expired.priced_subtotal.delta == 40
    for decision in ("rfi", "reopened"):
        review = reviewed.record(
            ReviewAction(
                row_id=reviewed.schedule.rows[3].row_id,
                decision=decision,
                reviewer="QS",
                note="Who supplies the outlet?",
            )
        )
        report = estimate(review)
        assert report.lines[3].decision == decision and report.lines[3].extension is None
        assert report.total is None and report.priced_subtotal.delta == Decimal("320.04")
        assert report.review.actions[-1].note == "Who supplies the outlet?"
    schedule = reviewed.schedule.model_copy(deep=True)
    schedule.before.unmeasured_model_entities["POINT"] = 1
    review = QuantityReview.from_schedule(schedule)
    review = review.model_copy(update={"actions": reviewed.actions})
    mapping = PriceMap.model_validate_json(read_json(MAP)).model_copy(
        update={"schedule_sha256": review.schedule_sha256}
    )
    report = price_takeoff(
        review,
        PriceBook.model_validate_json(read_json(BOOK)),
        mapping,
        PricingPolicy(as_of=date(2026, 6, 30)),
    )
    assert report.total is None and report.coverage_warnings and not report.unpriced_rows


def test_price_cli_reproduces_review_and_refuses_changed_inputs_or_overwrite(
    reviewed, tmp_path, capsys
):
    src = tmp_path / "review.json"
    src.write_text(reviewed.model_dump_json())
    blank = tmp_path / "blank.json"
    assert run(src, *SOURCE, "--template", blank) == 0
    assert PriceMap.model_validate_json(read_json(blank)) == PriceMap.template(reviewed)
    out = tmp_path / "estimate.json"
    assert run(src, *SOURCE, *INPUTS, "--output", out) == 0
    assert "change +360.04" in capsys.readouterr().err
    assert run(src, *SOURCE, *INPUTS[:-1], "2027-01-01") == 0
    incomplete = capsys.readouterr()
    assert "Total withheld. 1 unpriced row, 0 coverage warnings." in incomplete.err
    assert Estimate.model_validate_json(incomplete.out).total is None
    original = out.read_bytes()
    assert Estimate.model_validate_json(original).total.delta == Decimal("360.04")
    assert run(src, *SOURCE, *INPUTS, "--verify", out) == 0
    assert run(src, *SOURCE, *INPUTS, "--output", out) == 2
    altered = tmp_path / "altered.json"
    altered.write_bytes(original.replace(b"360.04", b"361.04"))
    assert run(src, *SOURCE, *INPUTS, "--verify", altered) == 2
    assert "differs" in capsys.readouterr().err
    changed = tmp_path / "other-book.json"
    changed.write_text(read_json(BOOK).replace("Synthetic inclusion", "Different source"))
    assert run(src, *SOURCE, "--book", changed, *INPUTS[2:], "--verify", out) == 2
    for args in (
        [],
        ["--before", AFTER, "--after", BEFORE, *INPUTS],
        [*SOURCE, *INPUTS, "--markup-percent", "-1"],
        [*SOURCE, *INPUTS, "--waste-percent", "NaN"],
    ):
        denied = tmp_path / "denied.json"
        assert run(src, *args, "--output", denied) == 2
        assert not denied.exists()
    assert out.read_bytes() == original


def test_price_zip_and_originals_agree_and_altered_sheet_stops_delivery(reviewed, tmp_path, capsys):
    packet = tmp_path / "office.zip"
    export_review_packet(reviewed, BEFORE, AFTER, packet, with_manifest=True)
    assert run(packet, *INPUTS, "--require-manifest") == 0
    assert Estimate.model_validate_json(capsys.readouterr().out) == estimate(reviewed)
    altered = tmp_path / "altered.zip"
    with ZipFile(packet) as source, ZipFile(altered, "w") as dest:
        for name in source.namelist():
            dest.writestr(
                name, source.read(name) + (b"changed" if name == "quantities.csv" else b"")
            )
    out = tmp_path / "untrusted.json"
    assert run(altered, *INPUTS, "--output", out) == 2
    assert not out.exists()
    stripped = tmp_path / "stripped.zip"
    with ZipFile(packet) as source, ZipFile(stripped, "w") as dest:
        for name in source.namelist():
            if name != "manifest.json":
                dest.writestr(name, source.read(name))
    assert run(stripped, *INPUTS, "--require-manifest", "--output", out) == 2
    assert not out.exists()
