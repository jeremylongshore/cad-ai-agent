"""Reconcile cached spreadsheet results and source links with the reviewed DXFs."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.cli.estimate_workbook import _number
from cad_dxf_agent.core.price_book import PriceBook, PriceMap
from cad_dxf_agent.core.priced_takeoff import PricingPolicy, price_takeoff
from cad_dxf_agent.core.takeoff_comparison import compare_takeoff
from cad_dxf_agent.core.takeoff_review import QuantityReview, ReviewAction

ROOT = Path(__file__).resolve().parents[2]
OFFICE = ROOT / "src/cad_dxf_agent/examples/office"
BEFORE, AFTER = OFFICE / "issued.dxf", OFFICE / "addendum.dxf"
RATES = ROOT / "tests/fixtures/revision/pricing"
BOOK, MAP = RATES / "office-book.json", RATES / "office-map.json"


@pytest.fixture(scope="module")
def reviewed():
    review = QuantityReview.from_schedule(compare_takeoff(BEFORE, AFTER, unit="ft"))
    for row in review.schedule.rows:
        review = review.record(ReviewAction(row_id=row.row_id, decision="accepted", reviewer="QS"))
    return review


def export(root, review, *args, book=BOOK, day="2026-06-30"):
    src = root / "source.json"
    src.write_text(review.model_dump_json(), encoding="utf-8")
    return main(
        [
            "price-takeoff",
            str(src),
            "--before",
            str(BEFORE),
            "--after",
            str(AFTER),
            "--book",
            str(book),
            "--mapping",
            str(MAP),
            "--as-of",
            day,
            *map(str, args),
        ]
    )


def test_workbook_formula_cache_source_chain_and_exclusive_publish(reviewed, tmp_path):
    path = tmp_path / "estimate.xlsx"
    flags = ["--workbook", path, "--waste-percent", "10", "--markup-percent", "15"]
    assert export(tmp_path, reviewed, *flags) == 0
    first = path.read_bytes()
    assert export(tmp_path, reviewed, *flags) == 2
    assert path.read_bytes() == first
    raw = load_workbook(path)
    cached = load_workbook(path, data_only=True)
    assert raw.sheetnames == ["Summary", "Lines", "Calculation", "Rates", "Exclusions", "Sources"]
    assert all(ws.print_area and ws.print_title_rows for ws in raw)
    assert raw["Summary"]["D5"].value == "=ROUND(SUM(Lines!J4:J7),2)"
    assert raw["Lines"]["A6"].hyperlink.location == "Sources!A6"
    assert raw["Lines"]["G6"].hyperlink.location == "Rates!A6"
    assert raw["Lines"]["K6"].hyperlink.location == "Calculation!A8"
    assert raw["Calculation"]["F9"].value == "=ROUND(C9*E9,2)"
    assert raw["Calculation"]["E9"].value == "=Rates!E6"
    assert raw["Sources"]["D6"].value == "43"
    assert raw["Sources"]["E6"].value == "6, 7"
    assert raw["Sources"]["B6"].value == reviewed.schedule.rows[2].row_id
    assert cached["Rates"]["E6"].value == 52.5
    assert cached["Calculation"]["C9"].value == 6.096
    assert cached["Calculation"]["F9"].value == 320.04
    assert cached["Lines"]["J6"].value == 404.85
    assert cached["Summary"]["D5"].value == 455.45
    assert cached["Summary"]["B10"].value == reviewed.schedule.before.sha256


def test_workbook_unpriced_literal_long_text_and_print_breaks(reviewed, tmp_path):
    question = '=HYPERLINK("https://example.invalid") ' + "Long question. " * 300
    review = reviewed.record(
        ReviewAction(
            row_id=reviewed.schedule.rows[3].row_id, decision="rfi", reviewer="+QS", note=question
        )
    )
    data = json.loads(BOOK.read_text())
    data["prices"][0]["source"] = "=2+3"
    book = tmp_path / "book.json"
    book.write_text(json.dumps(data))
    output = tmp_path / "partial.xlsx"
    assert export(tmp_path, review, "--workbook", output, book=book, day="2027-01-01") == 0
    raw = load_workbook(output)
    assert raw["Summary"]["B5"].value == "Withheld"
    assert raw["Lines"]["J6"].value == "Unpriced"
    assert raw["Lines"]["H7"].value is None
    assert raw["Exclusions"]["D4"].value == "Rate expired"
    assert raw["Exclusions"]["C5"].value == "rfi"
    assert raw["Rates"]["H4"].data_type == "s" and raw["Rates"]["H4"].value == "=2+3"
    sources = raw["Sources"]
    assert sources["F7"].value == "+QS" and sources["G7"].data_type == "s"
    assert "".join(c.value or "" for c in sources["G"][6:]) == question.strip()
    assert sources.row_breaks.count >= 1


def test_workbook_refuses_unrepresentable_numbers_and_stale_review(reviewed, tmp_path):
    with pytest.raises(ValueError, match="precision"):
        _number(Decimal("12345678901234.56"))
    estimate = price_takeoff(
        reviewed,
        PriceBook.model_validate_json(BOOK.read_bytes()),
        PriceMap.model_validate_json(MAP.read_bytes()),
        PricingPolicy(as_of=date(2026, 6, 30)),
    )
    src = tmp_path / "estimate.json"
    src.write_text(estimate.model_dump_json().replace("360.04", "360.05"))
    output = tmp_path / "denied.xlsx"
    assert export(tmp_path, reviewed, "--verify", src, "--workbook", output) == 2
    assert not output.exists()


def test_rfi_memo_is_editable_and_preserves_the_latest_question(reviewed, tmp_path):
    from docx import Document

    row = reviewed.schedule.rows[3]
    question = "=2+3 " + "Is the outlet in scope? " * 240 + "End of question"
    review = reviewed.record(
        ReviewAction(row_id=row.row_id, decision="rfi", reviewer="+QS", note=question)
    )
    path = tmp_path / "draft.docx"
    assert export(tmp_path, review, "--memo", path) == 0
    doc = Document(path)
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "DRAFT" in doc.sections[0].header.paragraphs[0].text
    assert "issued.dxf → addendum.dxf" in text and row.row_id in text
    assert text.count(question) == 1 and "Reviewer    +QS" in text
    assert "After handles    3C, 3E, 44" in text and "pages 8 and 9" in text
    assert "Cost impact    Unpriced" in text and "Schedule total    Withheld" in text
    assert "Responsible party    [Unassigned]" in text and "Reviewer disposition" in text
    assert any(p.paragraph_format.page_break_before for p in doc.paragraphs)
    reply = next(p for p in doc.paragraphs if p.text.startswith("Response"))
    reply.runs[-1].text = "By tenant"
    doc.save(path)
    assert export(tmp_path, review, "--memo", path) == 2
    assert "Response    By tenant" in [p.text for p in Document(path).paragraphs]


def test_rfi_memo_does_not_invent_questions_after_resolution(reviewed, tmp_path):
    from docx import Document

    key = reviewed.schedule.rows[2].row_id
    review = reviewed.record(
        ReviewAction(row_id=key, decision="rfi", reviewer="QS", note="Check length?")
    ).record(
        ReviewAction(
            row_id=key,
            decision="corrected",
            reviewer="Owner",
            before=0,
            after=22,
            note="Site measurement",
        )
    )
    path = tmp_path / "answered.docx"
    assert export(tmp_path, review, "--memo", path) == 0
    text = "\n".join(p.text for p in Document(path).paragraphs)
    assert "Check length?" not in text and "Responsible party" not in text
    assert "Site measurement" in text and "Reviewer    Owner" in text
    assert "change +352.04" in text and "change +392.04" in text
    assert all(row.row_id in text for row in reviewed.schedule.rows)


def test_estimate_packet_reissue_checks_drawings_and_deliverables(reviewed, tmp_path, capsys):
    from io import BytesIO
    from zipfile import ZipFile

    from cad_dxf_agent.cli.estimate_packet import digest
    from cad_dxf_agent.cli.packet import publish_packet

    packet = tmp_path / "bid.zip"
    assert export(tmp_path, reviewed, "--packet", packet) == 0
    pin = digest(packet)
    assert pin in capsys.readouterr().out
    with ZipFile(packet) as z:
        contents = {key: z.read(key) for key in z.namelist() if key != "manifest.json"}
        assert z.read("before.dxf") == BEFORE.read_bytes()
        assert z.read("after.dxf") == AFTER.read_bytes()
        assert z.read("changes.pdf").startswith(b"%PDF")
        assert b"review-estimate" in z.read("README.txt")
        assert json.loads(z.read("estimate.json"))["total"]["delta"] == "360.04"
        assert b"office-book.json" not in z.read("manifest.json")
        sheet = load_workbook(BytesIO(z.read("estimate.xlsx")), data_only=True)
        assert sheet["Summary"]["D5"].value == 360.04

    def check(path, *flags, receipt=None):
        return main(
            ["review-estimate", str(path), "--sha256", receipt or digest(path), *map(str, flags)]
        )

    copy = tmp_path / "copy.zip"
    assert check(packet) == 0
    assert "selected quotes only" in capsys.readouterr().out
    assert check(packet, "--book", BOOK, "--mapping", MAP, "--reissue", copy) == 0
    assert copy.read_bytes() == packet.read_bytes()
    assert check(packet, "--reissue", copy) == 2

    denied = tmp_path / "denied.zip"
    altered = tmp_path / "repacked.zip"
    publish_packet(altered, {**contents, "estimate.xlsx": b"edited"}, manifest="estimate")
    assert check(altered, "--reissue", denied, receipt=pin) == 2
    assert "supplied SHA-256" in capsys.readouterr().err
    assert check(altered, "--reissue", denied) == 2
    assert "estimate.xlsx differs" in capsys.readouterr().err

    stale = tmp_path / "changed.json"
    stale.write_bytes(BOOK.read_bytes().replace(b"52.50", b"52.51"))
    assert check(packet, "--book", stale, "--mapping", MAP, "--reissue", denied) == 2
    assert "rates or policy" in capsys.readouterr().err
    for name, changed in (
        ("after.dxf", contents["after.dxf"] + b" "),
        ("estimate.json", contents["estimate.json"].replace(b"360.04", b"360.05")),
    ):
        bad = tmp_path / (name + ".zip")
        publish_packet(bad, {**contents, name: changed}, manifest="estimate")
        assert check(bad, "--reissue", denied) == 2
    assert not denied.exists() and digest(copy) == pin


def test_estimate_packet_without_private_book_keeps_expired_rates_unpriced(
    reviewed, tmp_path, capsys
):
    from cad_dxf_agent.cli.estimate_packet import digest

    packet = tmp_path / "expired.zip"
    assert export(tmp_path, reviewed, "--packet", packet, day="2027-01-01") == 0
    assert main(["review-estimate", str(packet), "--sha256", digest(packet)]) == 0
    assert "Total withheld. 1 unpriced" in capsys.readouterr().out
