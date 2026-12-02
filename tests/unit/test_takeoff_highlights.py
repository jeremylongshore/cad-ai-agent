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
    assert "cad-dxf-agent[draw]" in capsys.readouterr().err and not result.exists()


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
