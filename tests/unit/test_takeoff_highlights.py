import builtins
import json
from pathlib import Path

import ezdxf
import pypdfium2 as pdfium
import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core import zone_detector

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/revision/clean"


def schedule_for(before, after, tmp_path, capsys):
    assert main(["compare-takeoff", str(before), str(after), "--unit", "ft", "--json"]) == 0
    schedule = tmp_path / "schedule.json"
    schedule.write_text(capsys.readouterr().out)
    return schedule


@pytest.fixture
def inputs(tmp_path, capsys):
    before, after = FIXTURES / "master.dxf", FIXTURES / "revision.dxf"
    return schedule_for(before, after, tmp_path, capsys), before, after


def render(schedule, row_id, before, after, pdf, *args):
    return main(
        [
            "review-takeoff",
            str(schedule),
            "--row",
            row_id,
            "--before",
            str(before),
            "--after",
            str(after),
            "--pdf",
            str(pdf),
            *args,
        ]
    )


def pages(path):
    with pdfium.PdfDocument(path) as doc:
        assert len(doc) == 2
        for page in doc:
            text = page.get_textpage().get_text_bounded()
            raster = page.render(scale=1).to_pil().convert("RGB")
            # Only count highlight strokes within the model-space plot.
            w, h = raster.size
            colors = raster.crop((0, int(0.21 * h), w, int(0.71 * h))).getcolors(w * h)
            red = sum(count for count, (r, g, b) in colors if r > g + 65 and r > b + 65)
            yield text, red


def test_render_corrected_geometry_and_verified_coordinates(inputs, tmp_path, capsys):
    schedule, before, after = inputs
    original = [p.read_bytes() for p in inputs]
    row = "f0210548bc38"
    reviewed = tmp_path / "reviewed.json"
    assert (
        main(
            [
                "review-takeoff",
                str(schedule),
                "--row",
                row,
                "--correct",
                "295",
                "330",
                "--reviewer",
                "J Lee",
                "--note",
                "Field measurement",
                "--save",
                str(reviewed),
            ]
        )
        == 0
    )
    result = tmp_path / "row.pdf"
    assert render(reviewed, row, before, after, result) == 0
    data = json.loads(schedule.read_text())
    for (text, red), side, reviewed_amount in zip(
        pages(result), ("before", "after"), ("295.00", "330.00"), strict=True
    ):
        assert data[side]["sha256"] in text and row in text
        assert "Selected X [0, 60]" in text and "Y [0, 30]" in text
        assert "59, 5A, 5B" in text and "Model X (meters)" in text
        assert (
            f"Reviewed {side} {reviewed_amount} ft" in text and "Reviewed delta +35.00 ft" in text
        )
        assert "Measured delta +32.80 ft" in text and red > 200
    assert [p.read_bytes() for p in inputs] == original
    previous = result.read_bytes()
    assert render(reviewed, row, before, after, result) == 2
    assert "already exists" in capsys.readouterr().err and result.read_bytes() == previous


def test_added_insert_draws_only_revision(inputs, tmp_path):
    schedule, before, after = inputs
    result = tmp_path / "added.pdf"
    assert render(schedule, "f46d1776", before, after, result) == 0
    (issued, issued_red), (revision, revision_red) = pages(result)
    assert "No contributing geometry" in issued and issued_red == 0
    assert "1.00 ea" in revision and "Selected X" in revision and revision_red > 10


def test_invalid_source_review_and_mixed_modes_publish_nothing(inputs, tmp_path, capsys):
    schedule, before, after = inputs
    row = "f0210548bc38"
    result = tmp_path / "row.pdf"
    assert render(schedule, row, after, before, result) == 2
    assert "source hash differs" in capsys.readouterr().err
    assert render(schedule, row, before, after, result, "--accept", "--reviewer", "J") == 2
    assert main(["review-takeoff", str(schedule), "--row", row, "--pdf", str(result)]) == 2
    altered = json.loads(schedule.read_text())
    altered["rows"][0]["before_items"][0]["entity_handles"] = ["ABC"]
    schedule.write_text(json.dumps(altered))
    assert render(schedule, row, before, after, result) == 2
    assert "do not reproduce" in capsys.readouterr().err and not result.exists()


def test_missing_drawing_extra_explains_install(inputs, tmp_path, capsys, monkeypatch):
    schedule, before, after = inputs
    original_import = builtins.__import__

    def without_draw(name, *args, **kwargs):
        if name == "matplotlib":
            raise ImportError(name)
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_draw)
    result = tmp_path / "missing.pdf"
    assert render(schedule, "f0210548", before, after, result) == 2
    message = capsys.readouterr().err
    assert "cad-dxf-agent[draw]" in message and not result.exists()
    assert 'install -r web/backend/requirements-pillow.txt ".[draw]"' in message
    assert "python scripts/verify_pillow.py" in message
    assert (
        main(
            [
                "review-takeoff",
                str(schedule),
                "--before",
                str(before),
                "--after",
                str(after),
                "--pdf-changes",
                str(result),
            ]
        )
        == 2
    )
    message = capsys.readouterr().err
    assert "cad-dxf-agent[draw]" in message and not result.exists()
    assert 'install -r web/backend/requirements-pillow.txt ".[draw]"' in message
    assert "python scripts/verify_pillow.py" in message


def test_skipped_room_geometry_labeled_on_affected_page(tmp_path, capsys, monkeypatch):
    before, after = tmp_path / "before.dxf", tmp_path / "after.dxf"
    doc = ezdxf.new()
    doc.units = ezdxf.units.M
    wall = doc.modelspace()
    for start, end in [((0, 0), (3, 0)), ((3, 0), (3, 3)), ((3, 3), (0, 3)), ((0, 3), (0, 0))]:
        wall.add_line(start, end)
    doc.saveas(before)
    wall.add_line((-1, 1), (4, 1))
    doc.saveas(after)
    monkeypatch.setattr(zone_detector, "_MAX_WALL_CROSSINGS", 0)
    schedule = schedule_for(before, after, tmp_path, capsys)
    room_id = next(
        row["row_id"]
        for row in json.loads(schedule.read_text())["rows"]
        if row["category"] == "area"
    )
    result = tmp_path / "room.pdf"
    assert render(schedule, room_id, before, after, result) == 0
    (first, _), (second, _) = pages(result)
    assert "Room detection is incomplete" not in first
    assert "Room detection is incomplete" in second and "Unavailable" in second
    packet = tmp_path / "room-packet.pdf"
    assert (
        main(
            [
                "review-takeoff",
                str(schedule),
                "--before",
                str(before),
                "--after",
                str(after),
                "--pdf-changes",
                str(packet),
            ]
        )
        == 0
    )
    with pdfium.PdfDocument(packet) as pdf:
        index = pdf[0].get_textpage().get_text_bounded()
        assert room_id[:12] in index and "Unavailable" in index


def test_original_curve_exclusions_reproduce_the_saved_v1_schedule(tmp_path):
    from cad_dxf_agent.core.takeoff_comparison import compare_takeoff
    from cad_dxf_agent.core.takeoff_review import schedule_digest

    sourced = FIXTURES.parents[1] / "dxf_zoo" / "sourced"
    before, after = sourced / "jscad-2Darcs.dxf", sourced / "jscad-2Dcircles.dxf"
    schedule = compare_takeoff(before, after, unit="in", version=1)
    # Produced by the original measurement rules at commit 466aae4 for these source files.
    assert (
        schedule_digest(schedule)
        == "1f301fff8cbcda149db66514121b604edb63cf4e0ca9d5a65d1c4920cfb9d381"
    )
    saved = tmp_path / "v1.json"
    saved.write_text(schedule.model_dump_json(), encoding="utf-8")
    pdf = tmp_path / "v1.pdf"
    row = next(row for row in schedule.rows if row.scope == "Title Block")
    assert render(saved, row.row_id, before, after, pdf) == 0
    assert all("185.75 in" in text for text, _ in pages(pdf))


def test_vertical_riser_is_visible_on_both_plan_highlights(tmp_path, capsys):
    before, after = tmp_path / "before.dxf", tmp_path / "after.dxf"
    for path, top in ((before, 10), (after, 12)):
        doc = ezdxf.new(units=ezdxf.units.FT)
        doc.layers.add("RISER")
        doc.modelspace().add_line((7, 9, 2), (7, 9, top), dxfattribs={"layer": "RISER"})
        doc.saveas(path)
    schedule = schedule_for(before, after, tmp_path, capsys)
    (row,) = json.loads(schedule.read_text())["rows"]
    pdf = tmp_path / "riser.pdf"
    assert render(schedule, row["row_id"], before, after, pdf) == 0
    for (text, red), top in zip(pages(pdf), (10, 12), strict=True):
        assert f"Z [2, {top}]" in text
        assert red > 10


def test_packet_indexes_changed_and_reviewed_rows_across_pages(tmp_path, capsys, monkeypatch):
    from cad_dxf_agent.core.takeoff_review import ReviewAction, load_review

    before, after = tmp_path / "issued.dxf", tmp_path / "addendum.dxf"
    for path, scale in ((before, 1), (after, 12)):
        doc = ezdxf.new(units=ezdxf.units.FT if scale == 1 else ezdxf.units.IN)
        model = doc.modelspace()
        for i in range(19):
            layer = f"Segment {i:02}"
            doc.layers.add(layer)
            if (i == 1 and path == before) or (i == 2 and path == after):
                continue
            # Last three physical lengths match across the two drawings.
            length = 5 if scale == 1 or i >= 16 else 7
            model.add_line((0, i * scale), (length * scale, i * scale), dxfattribs={"layer": layer})
        doc.saveas(path)
    saved = schedule_for(before, after, tmp_path, capsys)
    review = load_review(saved)
    by_scope = {r.scope: r for r in review.schedule.rows}
    for scope, decision in (
        ("Segment 00", {"decision": "accepted"}),
        (
            "Segment 16",
            {"decision": "corrected", "before": 4, "after": 7, "note": "Site measurement"},
        ),
        ("Segment 17", {"decision": "rfi", "note": "Check the layout"}),
    ):
        review = review.record(
            ReviewAction(row_id=by_scope[scope].row_id, reviewer="Estimator", **decision)
        )
    saved = tmp_path / "reviewed.json"
    saved.write_text(review.model_dump_json())
    originals = [p.read_bytes() for p in (before, after, saved)]
    # Two reads to remeasure, then two to render all 36 source views.
    from unittest.mock import Mock

    from ezdxf.addons.drawing import Frontend

    layouts = []
    draw_layout = Frontend.draw_layout

    def record_layout(frontend, layout, *args, **kwargs):
        layouts.append(layout.doc)
        return draw_layout(frontend, layout, *args, **kwargs)

    monkeypatch.setattr(Frontend, "draw_layout", record_layout)
    reads = Mock(wraps=ezdxf.readfile)
    monkeypatch.setattr(ezdxf, "readfile", reads)
    out = tmp_path / "changes.pdf"
    assert (
        main(
            [
                "review-takeoff",
                str(saved),
                "--before",
                str(before),
                "--after",
                str(after),
                "--pdf-changes",
                str(out),
            ]
        )
        == 0
    )
    assert reads.call_count == 4
    assert len(layouts) == 2 and layouts[0] is not layouts[1]
    with pdfium.PdfDocument(out) as doc:
        assert len(doc) == 38
        texts = [p.get_textpage().get_text_bounded() for p in doc]
        assert "Index 1 of 2" in texts[0] and "Index 2 of 2" in texts[1]
        assert "18 of 19 schedule rows included" in texts[0]
        assert "added" in texts[0] and "removed" in texts[0]
        assert by_scope["Segment 18"].row_id[:12] not in "".join(texts)
        for i in range(18):
            row = by_scope[f"Segment {i:02}"]
            index = texts[i // 16]
            first = 3 + 2 * i
            assert row.row_id[:12] in index and f"{first}–{first + 1}" in index
            for offset, source in enumerate((review.schedule.before, review.schedule.after)):
                text = texts[first - 1 + offset]
                assert (
                    row.row_id in text
                    and source.sha256 in text
                    and f"Page {first + offset}" in text
                )
        assert "corrected" in texts[1] and "+3.00 ft" in texts[1] and "rfi" in texts[1]
        assert "No contributing geometry" in texts[4] and "No contributing geometry" in texts[7]
        assert "Site measurement" in texts[-4] and "Check the layout" in texts[-1]
    import csv
    import io

    from cad_dxf_agent.cli.takeoff_exports import write_review_csv

    spreadsheet = io.StringIO()
    write_review_csv(review, spreadsheet)
    records = {r["Scope"]: r for r in csv.DictReader(io.StringIO(spreadsheet.getvalue()))}
    with pdfium.PdfDocument(out) as doc:
        for scope, record in records.items():
            for side in ("Before", "After"):
                target = record[f"{side} source"]
                if scope == "Segment 18":
                    assert target == f"{side.lower()}.dxf"
                else:
                    pdf_name, number = target.split("#page=")
                    assert pdf_name == out.name
                    text = doc[int(number) - 1].get_textpage().get_text_bounded()
                    assert record["Row ID"] in text
                    assert f"{side} /" in text
    assert originals == [p.read_bytes() for p in (before, after, saved)]


def test_hidden_only_model_restores_empty_view_after_highlight(tmp_path, capsys):
    from cad_dxf_agent.core.takeoff_highlights import export_highlight_pdf
    from cad_dxf_agent.core.takeoff_review import load_review

    before, after = tmp_path / "old.dxf", tmp_path / "new.dxf"
    for path, length in ((before, 1500), (after, 3000)):
        doc = ezdxf.new(units=ezdxf.units.MM)
        doc.layers.new("A").off()
        doc.modelspace().add_line((1000, 1000), (length, 2000), dxfattribs={"layer": "A"})
        if path == before:
            doc.layers.new("B").off()
            doc.modelspace().add_line((-300, -100), (-5, -200), dxfattribs={"layer": "B"})
        doc.saveas(path)
    review = load_review(schedule_for(before, after, tmp_path, capsys))
    selected = next(row for row in review.schedule.rows if row.scope == "B")
    all_rows, single = tmp_path / "changes.pdf", tmp_path / "selected.pdf"
    export_highlight_pdf(review, before, after, all_rows)
    export_highlight_pdf(review, before, after, single, row_id=selected.row_id)

    def plot(page):
        image = page.render(scale=1).to_pil()
        return image.crop((0, image.height // 5, image.width, image.height * 4 // 5)).tobytes()

    with pdfium.PdfDocument(all_rows) as packet, pdfium.PdfDocument(single) as reference:
        assert len(packet) == 5
        for index in (0, 1):
            assert plot(packet[3 + index]) == plot(reference[index])


def test_empty_packet_checks_sources_and_keeps_existing_files(tmp_path, capsys):
    src = FIXTURES / "master.dxf"
    schedule = schedule_for(src, src, tmp_path, capsys)
    output = tmp_path / "no-changes.pdf"
    command = [
        "review-takeoff",
        str(schedule),
        "--before",
        str(src),
        "--after",
        str(src),
        "--pdf-changes",
        str(output),
    ]
    assert main(command) == 0
    data = output.read_bytes()
    with pdfium.PdfDocument(output) as pdf:
        assert len(pdf) == 1
        assert "No measured changes" in pdf[0].get_textpage().get_text_bounded()
    assert main(command) == 2 and output.read_bytes() == data
    command[-1] = str(tmp_path / "wrong-source.pdf")
    command[5] = str(FIXTURES / "revision.dxf")
    assert main(command) == 2 and not Path(command[-1]).exists()
    assert "source hash differs" in capsys.readouterr().err


def test_packet_render_failure_does_not_publish_partial_file(inputs, tmp_path, monkeypatch):
    from matplotlib.backends.backend_pdf import PdfPages

    schedule, before, after = inputs
    output = tmp_path / "partial.pdf"
    calls = []

    def fail_after_first_page(pdf, *args, **kwargs):
        calls.append(pdf.get_pagecount())
        if pdf.get_pagecount() == 2:
            raise ValueError("cannot draw second source")
        original(pdf, *args, **kwargs)

    original = PdfPages.savefig
    monkeypatch.setattr(PdfPages, "savefig", fail_after_first_page)
    assert (
        main(
            [
                "review-takeoff",
                str(schedule),
                "--before",
                str(before),
                "--after",
                str(after),
                "--pdf-changes",
                str(output),
            ]
        )
        == 2
    )
    assert calls == [0, 1, 2] and not output.exists()


def test_incomplete_rail_highlights_the_unmeasured_spline(tmp_path, capsys):
    before, after = tmp_path / "straight.dxf", tmp_path / "curved.dxf"
    for path in (before, after):
        doc = ezdxf.new(units=ezdxf.units.FT)
        model = doc.modelspace()
        if path == before:
            model.add_line((0, 0), (10, 0))
        else:
            curve = model.add_spline([(0, 0), (3, 3), (7, 3), (10, 0)])
        doc.saveas(path)
    schedule = schedule_for(before, after, tmp_path, capsys)
    row = json.loads(schedule.read_text())["rows"][0]
    pdf = tmp_path / "source-views.pdf"
    assert render(schedule, row["row_id"], before, after, pdf) == 0
    (old_text, old_red), (new_text, new_red) = pages(pdf)
    assert old_red > 0 and new_red > 0
    assert "10.00 ft" in old_text
    assert "Length unavailable" in new_text and "SPLINE" in new_text
    assert f"Handles: {curve.dxf.handle}" in new_text
