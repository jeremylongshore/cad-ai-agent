import csv
import io
import json
from pathlib import Path
from zipfile import ZipFile

import ezdxf
import pdfplumber
import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core import takeoff_highlights
from cad_dxf_agent.core.takeoff_comparison import compare_takeoff
from cad_dxf_agent.core.takeoff_review import ReviewAction, load_review


@pytest.fixture
def project(tmp_path):
    before = tmp_path / "first" / "site.dxf"
    after = tmp_path / "second" / "site.dxf"
    for target, length in ((before, 10), (after, 25)):
        target.parent.mkdir()
        doc = ezdxf.new()
        doc.units = ezdxf.units.FT
        doc.modelspace().add_line((0, 0), (length, 0), dxfattribs={"layer": "RUN"})
        doc.saveas(target)
    schedule = compare_takeoff(before, after, unit="ft", version=6)
    review = tmp_path / "reviewed.json"
    review.write_text(schedule.model_dump_json())
    return review, before, after


def packet(project, target, *args):
    review, first, second = map(str, project)
    return main(
        [
            "review-takeoff",
            review,
            "--before",
            first,
            "--after",
            second,
            "--packet",
            str(target),
            *args,
        ]
    )


def test_portable_packet_replays_historical_schedule_and_decisions(
    project, tmp_path, capsys, monkeypatch
):
    saved, before, after = project
    review = load_review(saved)
    row = next(r for r in review.schedule.rows if r.scope == "RUN")
    for action in (
        ReviewAction(
            row_id=row.row_id, reviewer="Lee", decision="rfi", note="Check bend", minutes=1
        ),
        ReviewAction(
            row_id=row.row_id,
            reviewer="Ríos",
            decision="corrected",
            note="Site check",
            before=10,
            after=23,
            minutes=2,
        ),
    ):
        review = review.record(action)
    saved.write_text(review.model_dump_json(), encoding="utf-8")
    out = tmp_path / "handoff.zip"
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "946684800")
    assert packet(project, out) == 0
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1609459200")
    repeat = tmp_path / "second delivery.zip"
    assert packet(project, repeat) == 0
    assert repeat.read_bytes() == out.read_bytes()
    capsys.readouterr()
    recipient = tmp_path / "recipient"
    with ZipFile(out) as archive:
        assert archive.testzip() is None
        assert set(archive.namelist()) == {
            "before.dxf",
            "after.dxf",
            "changes.pdf",
            "quantities.html",
            "review.json",
            "quantities.csv",
            "README.txt",
        }
        assert archive.read("before.dxf") == before.read_bytes()
        assert archive.read("after.dxf") == after.read_bytes()
        assert "review-takeoff review.json --verify" in archive.read("README.txt").decode()
        archive.extractall(recipient)
    assert load_review(recipient / "review.json") == review
    with pdfplumber.open(recipient / "changes.pdf") as pdf:
        assert len(pdf.pages) == 3
        assert row.row_id[:12] in pdf.pages[0].extract_text()
    assert (
        main(
            [
                "review-takeoff",
                str(recipient / "review.json"),
                "--verify",
                "--before",
                str(recipient / "before.dxf"),
                "--after",
                str(recipient / "after.dxf"),
                "--csv",
            ]
        )
        == 0
    )
    output = capsys.readouterr()
    assert "measurement version 6" in output.err
    assert output.out == (recipient / "quantities.csv").read_text(encoding="utf-8")
    assert main(["review-takeoff", str(out), "--csv"]) == 0
    direct = capsys.readouterr()
    assert direct.out == output.out
    assert "quantities.csv" in direct.err and "measurement version 6" in direct.err
    saved_decision = tmp_path / "new-decision.json"
    assert (
        main(
            [
                "review-takeoff",
                str(out),
                "--row",
                row.row_id,
                "--reopen",
                "--reviewer",
                "Lee",
                "--save",
                str(saved_decision),
            ]
        )
        == 0
    )
    assert load_review(saved_decision).actions[-1].decision == "reopened"
    assert repeat.read_bytes() == out.read_bytes()
    rows = {r["Row ID"]: r for r in csv.DictReader(io.StringIO(output.out))}
    assert rows[row.row_id]["Reviewed delta"] == "13.0"
    assert rows[row.row_id]["Reviewer"] == "Ríos"
    reopened = review.record(ReviewAction(row_id=row.row_id, reviewer="Lee", decision="reopened"))
    saved.write_text(reopened.model_dump_json(), encoding="utf-8")
    changed = tmp_path / "reopened.zip"
    assert packet(project, changed) == 0
    assert changed.read_bytes() != out.read_bytes()


def test_packet_uses_same_snapshots_to_render_and_archive(project, tmp_path, monkeypatch):
    _, before, after = project
    expected = (before.read_bytes(), after.read_bytes())
    original = takeoff_highlights.render_source_highlights

    def replace_inputs(*args, **kwargs):
        before.write_bytes(b"changed externally during export")
        after.write_bytes(b"changed externally during export")
        original(*args, **kwargs)

    monkeypatch.setattr(takeoff_highlights, "render_source_highlights", replace_inputs)
    dest = tmp_path / "packet.zip"
    assert packet(project, dest) == 0
    with ZipFile(dest) as archive:
        assert (archive.read("before.dxf"), archive.read("after.dxf")) == expected


def test_refused_packet_does_not_publish_or_replace(project, tmp_path, capsys, monkeypatch):
    saved, before, _ = project
    out = tmp_path / "reject.zip"
    for flags in (("--row", load_review(saved).schedule.rows[0].row_id), ("--save", str(saved))):
        assert packet(project, out, *flags) == 2
        assert not out.exists()
    assert packet(project, tmp_path / "typo.pdf") == 2
    assert not (tmp_path / "typo.pdf").exists()

    def compete(*args, **kwargs):
        out.write_bytes(b"another export")
        Path(args[3]).write_bytes(b"staged PDF")

    monkeypatch.setattr(takeoff_highlights, "render_source_highlights", compete)
    assert packet(project, out) == 2
    assert out.read_bytes() == b"another export"
    assert packet(project, out) == 2
    assert out.read_bytes() == b"another export"
    before.write_bytes(before.read_bytes() + b"\n")
    invalid = tmp_path / "stale.zip"
    assert packet(project, invalid) == 2
    assert "source hash differs" in capsys.readouterr().err
    assert not invalid.exists()


def test_render_error_keeps_partial_pdf_out_of_packet(project, tmp_path, capsys, monkeypatch):
    def broken_render(review, first, second, staging):
        staging.write_bytes(b"%PDF-partial")
        raise ValueError("failed to render a source view")

    monkeypatch.setattr(takeoff_highlights, "render_source_highlights", broken_render)
    destination = tmp_path / "incomplete.zip"
    assert packet(project, destination) == 2
    assert "failed to render" in capsys.readouterr().err
    assert not destination.exists()


@pytest.mark.parametrize(
    ("member", "change", "reason"),
    [
        ("before.dxf", "change", "source hash differs"),
        ("after.dxf", "change", "source hash differs"),
        ("quantities.csv", "change", "quantities.csv differs"),
        ("quantities.html", "change", "quantities.html differs"),
        ("changes.pdf", "omit", "exactly one changes.pdf"),
        ("review.json", "omit", "exactly one review.json"),
        ("quantities.csv", "omit", "exactly one quantities.csv"),
        ("before.dxf", "duplicate", "exactly one before.dxf"),
    ],
)
def test_changed_quantity_packet_rejects_output(project, tmp_path, capsys, member, change, reason):
    packet_path = tmp_path / "received.zip"
    assert packet(project, packet_path) == 0
    altered = tmp_path / "modified.zip"
    with ZipFile(packet_path) as original, ZipFile(altered, "x") as output:
        for name in original.namelist():
            data = original.read(name)
            if name == member:
                if change == "change":
                    data += b"\n"
                elif change == "omit":
                    continue
                else:
                    output.writestr(name, data)
                    with pytest.warns(UserWarning, match="Duplicate"):
                        output.writestr(name, data)
                    continue
            output.writestr(name, data)
    capsys.readouterr()
    dest = tmp_path / "checked.csv"
    assert main(["review-takeoff", str(altered), "--csv-file", str(dest)]) == 2
    error = capsys.readouterr()
    assert reason in error.err and error.out == ""
    assert not dest.exists()


def test_quantity_packet_rejects_wrong_file_and_source_override(project, tmp_path, capsys):
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a ZIP")
    assert main(["review-takeoff", str(bad)]) == 2
    assert "Cannot read quantity packet" in capsys.readouterr().err
    assert main(["review-takeoff", str(bad), "--before", str(project[1])]) == 2
    assert "omit --before and --after" in capsys.readouterr().err


def test_legacy_packet_reissues_original_csv_and_linked_table(tmp_path, capsys):
    archived = Path(__file__).parents[1] / "fixtures/revision/table_names/sender-v13.zip"
    with ZipFile(archived) as source:
        original_csv = source.read("quantities.csv")
        original_review = source.read("review.json")
    assert main(["review-takeoff", str(archived), "--csv"]) == 0
    assert capsys.readouterr().out.encode() == original_csv
    continued = tmp_path / "continued.zip"
    assert main(["review-takeoff", str(archived), "--packet", str(continued)]) == 0
    with ZipFile(continued) as packet:
        assert packet.read("quantities.csv") == original_csv
        assert json.loads(packet.read("review.json")) == json.loads(original_review)
        assert b'href="changes.pdf#page=2"' in packet.read("quantities.html")


def test_html_escapes_review_text_and_relinks_unchanged_accepted_row(project):
    from cad_dxf_agent.cli.quantity_table import write_quantity_html
    from cad_dxf_agent.core.takeoff_review import QuantityReview, schedule_digest

    _, before, _ = project
    schedule = compare_takeoff(before, before, unit="ft")
    review = QuantityReview(schedule=schedule, schedule_sha256=schedule_digest(schedule))
    (row,) = schedule.rows
    stream = io.StringIO()
    write_quantity_html(review, stream)
    assert "Model handles (1)" in stream.getvalue() and "#page=" not in stream.getvalue()
    review = review.record(
        ReviewAction(row_id=row.row_id, decision="accepted", reviewer="A & B", note="<quoted>")
    )
    stream = io.StringIO()
    write_quantity_html(review, stream)
    assert 'href="changes.pdf#page=2"' in stream.getvalue()
    assert 'href="changes.pdf#page=3"' in stream.getvalue()
    assert "A &amp; B" in stream.getvalue() and "&lt;quoted&gt;" in stream.getvalue()
