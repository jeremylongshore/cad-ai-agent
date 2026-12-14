import csv
import hashlib
import io
import json
import math
from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.pdf_classifier import PDF_IMPORT_SCOPE_KEY


def _plan(path, *, revision):
    doc = ezdxf.new()
    doc.units = ezdxf.units.IN if revision else ezdxf.units.FT
    scale = 12 if revision else 1
    model = doc.modelspace()

    def point(x, y):
        return (x * scale, y * scale)

    for layer in ["WALLS", "PIPE", "-AC", "DEMO", "NOTE"]:
        doc.layers.new(layer)
    # Two adjacent 10 x 10 rooms sharing a single wall. One grows by 2 ft.
    width = 22 if revision else 20
    for start, end in [
        ((0, 0), (width, 0)),
        ((width, 0), (width, 10)),
        ((width, 10), (0, 10)),
        ((0, 10), (0, 0)),
        ((10, 0), (10, 10)),
    ]:
        model.add_line(point(*start), point(*end), dxfattribs={"layer": "WALLS"})
    for i in range(25):
        model.add_line(point(i, 20), point(i + 1, 20), dxfattribs={"layer": "PIPE"})
    model.add_lwpolyline(
        [(*point(0, 40), 1), (*point(2 if revision else 4, 40), 0)],
        format="xyb",
        dxfattribs={"layer": "-AC"},
    )
    if not revision:
        model.add_line(point(0, 60), point(8, 60), dxfattribs={"layer": "DEMO"})
    doc.blocks.new("VALVE").add_circle((0, 0), 1)
    for i in range(2 if revision else 1):
        model.add_blockref("VALVE", point(i, 28))
    if revision:
        doc.blocks.new("TEE").add_circle((0, 0), 1)
        model.add_blockref("TEE", point(5, 28))
    model.add_text("NOTE", dxfattribs={"insert": point(6 if revision else 0, 80), "layer": "NOTE"})
    model.add_arc(point(0, 95), scale, 0, 90)
    doc.layout().add_line((0, 0), (50000 if revision else 2, 0), dxfattribs={"layer": "WALLS"})
    doc.saveas(path)


def _call(capsys, before, after, *args):
    assert main(["compare-takeoff", str(before), str(after), *args]) == 0
    return capsys.readouterr()


def test_signed_schedule_reconciles_mixed_units_and_evidence(tmp_path, capsys):
    before, after = tmp_path / "issued.dxf", tmp_path / "addendum.dxf"
    _plan(before, revision=False)
    _plan(after, revision=True)
    data = json.loads(_call(capsys, before, after, "--unit", "ft", "--json").out)
    assert data["before"]["sha256"] == hashlib.sha256(before.read_bytes()).hexdigest()
    assert data["after"]["sha256"] == hashlib.sha256(after.read_bytes()).hexdigest()
    assert data["before"]["drawing_unit"] == "feet" and data["after"]["drawing_unit"] == "inches"
    for source in (data["before"], data["after"]):
        assert source["excluded_paper_entities"] == 1
        assert source["unmeasured_model_entities"] == {"TEXT": 1}
    rows = {r["scope"]: r for r in data["rows"]}
    assert data["version"] == 19
    assert rows["0"]["before"] == rows["0"]["after"] == 1.57
    assert rows["WALLS"]["delta"] == 4 and rows["WALLS"]["before"] == 70
    assert rows["Enclosed area at elevation 0 ft"]["delta"] == pytest.approx(20, abs=0.04)
    assert rows["Enclosed area at elevation 0 ft"]["before"] == pytest.approx(200, abs=0.04)
    assert len(rows["Enclosed area at elevation 0 ft"]["before_items"]) == 2
    assert rows["PIPE"]["status"] == "unchanged"
    assert len(rows["PIPE"]["before_items"][0]["entity_handles"]) == 25
    assert rows["VALVE"]["delta"] == 1
    assert rows["TEE"]["status"] == "added"
    assert rows["DEMO"]["status"] == "removed" and rows["DEMO"]["delta"] == -8
    assert rows["-AC"]["delta"] == round(math.pi, 2) - round(2 * math.pi, 2)
    for row in rows.values():
        assert row["before"] + row["delta"] == pytest.approx(row["after"])
    for side, path in (("before", before), ("after", after)):
        assert main(["takeoff", str(path), "--unit", "ft", "--join-mm", "0.5", "--json"]) == 0
        items = json.loads(capsys.readouterr().out)["items"]
        for category in ("area", "symbol", "linear"):
            assert sum(x["quantity"] for x in items if x["category"] == category) == pytest.approx(
                sum(r[side] for r in rows.values() if r["category"] == category)
            )
    swapped = json.loads(_call(capsys, after, before, "--unit", "ft", "--json").out)
    for row in swapped["rows"]:
        assert row["row_id"] == rows[row["scope"]]["row_id"]
        assert row["delta"] == -rows[row["scope"]]["delta"]
    stream = _call(capsys, before, after, "--unit", "ft", "--csv")
    entries = list(csv.DictReader(io.StringIO(stream.out)))
    assert any(row["Scope"] == "'-AC" and float(row["Delta"]) < 0 for row in entries)
    assert "TEXT (1)" in stream.err and "ARC (1)" not in stream.err


def test_moved_annotation_has_no_material_delta_and_case_does_not_split_scope(tmp_path, capsys):
    a, b = tmp_path / "a.dxf", tmp_path / "b.dxf"
    for i, path in enumerate((a, b)):
        doc = ezdxf.new()
        doc.units = ezdxf.units.M
        name = "duct" if i else "DUCT"
        doc.layers.new(name)
        doc.modelspace().add_line((0, 0), (10, 0), dxfattribs={"layer": name})
        doc.modelspace().add_text("shifted", dxfattribs={"insert": (10 * i, 20 * i)})
        doc.saveas(path)
    data = json.loads(_call(capsys, a, b, "--unit", "m", "--json").out)
    (row,) = data["rows"]
    assert row["status"] == "unchanged" and row["delta"] == 0
    assert data["after"]["unmeasured_model_entities"] == {"TEXT": 1}


@pytest.mark.parametrize("mode", ["unitless", "pdf-import", "pdf", "invalid-tolerance", "missing"])
def test_unmeasurable_input_does_not_produce_zero_quantity_rows(tmp_path, capsys, mode):
    a, b = tmp_path / "first.dxf", tmp_path / "revised.dxf"
    doc = ezdxf.new()
    doc.units = ezdxf.units.FT
    doc.saveas(a)
    if mode == "unitless":
        doc.units = 0
    elif mode == "pdf-import":
        doc.ezdxf_metadata()[PDF_IMPORT_SCOPE_KEY] = "partial"
    elif mode == "pdf":
        b = b.with_suffix(".pdf")
    if mode != "missing":
        doc.saveas(b)
    args = ["--join-mm", "nan"] if mode == "invalid-tolerance" else []
    assert main(["compare-takeoff", str(a), str(b), "--unit", "ft", "--json", *args]) == 2
    out = capsys.readouterr()
    assert not out.out and out.err


def test_array_insert_counts_distinct_native_placements(tmp_path, capsys):
    a, b = tmp_path / "single.dxf", tmp_path / "array.dxf"
    doc = ezdxf.new()
    doc.units = ezdxf.units.M
    doc.blocks.new("FITTING").add_line((0, 0), (1, 0))
    insert = doc.modelspace().add_blockref("FITTING", (0, 0))
    doc.saveas(a)
    insert.grid((3, 4), (0, 2))
    actual_instances = len(list(insert.multi_insert()))
    assert actual_instances == 4
    doc.saveas(b)
    (row,) = json.loads(_call(capsys, a, b, "--unit", "m", "--json").out)["rows"]
    assert row["before"] == 1 and row["after"] == actual_instances
    assert row["after_items"][0]["entity_handles"] == [insert.dxf.handle]


def test_skipped_room_geometry_abstains_without_hiding_other_rows(tmp_path, capsys, monkeypatch):
    from cad_dxf_agent.core import zone_detector

    a, b = tmp_path / "issued.dxf", tmp_path / "revision.dxf"
    doc = ezdxf.new()
    doc.units = ezdxf.units.M
    model = doc.modelspace()
    for start, end in [((0, 0), (3, 0)), ((3, 0), (3, 3)), ((3, 3), (0, 3)), ((0, 3), (0, 0))]:
        model.add_line(start, end)
    doc.saveas(a)
    model.add_line((-1, 1), (4, 1))
    doc.saveas(b)
    monkeypatch.setattr(zone_detector, "_MAX_WALL_CROSSINGS", 0)
    data = json.loads(_call(capsys, a, b, "--unit", "m", "--json").out)
    room, linear = data["rows"]
    assert (
        room["status"] == "review"
        and room["before"] == 9
        and room["after"] is None
        and room["delta"] is None
    )
    assert data["after"]["room_warnings"]
    assert linear["delta"] == 5
    assert "9.00 → unavailable (review sq_m)" in _call(capsys, a, b, "--unit", "m").out


def test_terminal_preserves_two_decimals_for_large_quantities(capsys):
    directory = Path(__file__).resolve().parents[1] / "fixtures/revision/nasty/rotation_shift"
    before, after = directory / "master.dxf", directory / "revision.dxf"
    data = json.loads(_call(capsys, before, after, "--unit", "ft", "--json").out)
    area = next(row for row in data["rows"] if row["category"] == "area")
    assert area["delta"] == 0.04
    text = _call(capsys, before, after, "--unit", "ft").out
    assert f"{area['before']:.2f} → {area['after']:.2f} (+0.04 sq_ft)" in text


def test_direct_exports_preserve_unicode_and_source_files(tmp_path, capsys):
    before, after = tmp_path / "初版.dxf", tmp_path / "更新.dxf"
    doc = ezdxf.new()
    doc.units = ezdxf.units.FT
    doc.layers.new("隔壁")
    doc.saveas(before)
    doc.modelspace().add_line((0, 0), (20, 0), dxfattribs={"layer": "隔壁"})
    doc.saveas(after)
    source_bytes = [f.read_bytes() for f in (before, after)]
    schedule, table = tmp_path / "schedule.JSON", tmp_path / "quantity.csv"
    args = ["compare-takeoff", str(before), str(after), "--unit", "ft"]
    for path in (schedule, table):
        assert main([*args, "--output", str(path)]) == 0
        initial = path.read_bytes()
        assert main([*args, "--output", str(path)]) == 2 and path.read_bytes() == initial
    (row,) = json.loads(schedule.read_text(encoding="utf-8"))["rows"]
    (exported,) = csv.DictReader(io.StringIO(table.read_text(encoding="utf-8")))
    assert exported["Scope"] == row["scope"] == "隔壁" and float(exported["Delta"]) == 20
    assert (
        main(
            [
                "review-takeoff",
                str(schedule),
                "--row",
                row["row_id"],
                "--accept",
                "--reviewer",
                "Tester",
                "--save",
                str(tmp_path / "reviewed.json"),
            ]
        )
        == 0
    )
    assert main(["review-takeoff", str(tmp_path / "reviewed.json"), "--row", row["row_id"]]) == 0
    capsys.readouterr()
    missing = tmp_path / "new.json"
    assert main([*args, "--csv", "--output", str(missing)]) == 2
    assert (
        main(
            [
                "compare-takeoff",
                str(tmp_path / "bad.dxf"),
                str(after),
                "--unit",
                "ft",
                "--output",
                str(missing),
            ]
        )
        == 2
    )
    assert not missing.exists()
    assert source_bytes == [f.read_bytes() for f in (before, after)]


def test_legacy_stream_keeps_json_and_explains_unrepresentable_csv(tmp_path, monkeypatch):
    import sys

    doc = ezdxf.new()
    doc.units = ezdxf.units.FT
    before, after = tmp_path / "issued.dxf", tmp_path / "更新.dxf"
    doc.saveas(before)
    doc.layers.new("隔壁")
    doc.modelspace().add_line((0, 0), (2, 0), dxfattribs={"layer": "隔壁"})
    doc.saveas(after)
    for fmt in ([], ["--json"], ["--csv"]):
        raw = io.BytesIO()
        stream = io.TextIOWrapper(
            raw, encoding="cp1252", errors="backslashreplace", write_through=True
        )
        with monkeypatch.context() as patch:
            patch.setattr(sys, "stdout", stream)
            rc = main(["compare-takeoff", str(before), str(after), "--unit", "ft", *fmt])
        text = raw.getvalue().decode("cp1252")
        if fmt == ["--csv"]:
            assert rc == 2 and text == ""
        elif fmt == ["--json"]:
            assert rc == 0 and json.loads(text)["rows"][0]["scope"] == "隔壁"
        else:
            assert rc == 0 and " -> " in text and r"\u9694\u58c1" in text


def test_unmeasured_model_paths_abstain_per_side_and_layer(tmp_path, capsys):
    before, after = tmp_path / "issued.dxf", tmp_path / "revised.dxf"
    for path in (before, after):
        doc = ezdxf.new(units=ezdxf.units.FT)
        model = doc.modelspace()
        for layer in ("Rail", "Mixed", "New", "Control"):
            doc.layers.add(layer)
        model.add_line((0, 0), (6, 0), dxfattribs={"layer": "Mixed"})
        model.add_line((0, 10), (8 if path == before else 9, 10), dxfattribs={"layer": "Control"})
        if path == before:
            model.add_line((0, 20), (10, 20), dxfattribs={"layer": "Rail"})
        else:
            handles = {}
            for layer in ("RAIL", "Mixed", "New"):
                curve = model.add_spline(
                    [(0, 20), (3, 24), (8, 24), (10, 20)], dxfattribs={"layer": layer}
                )
                handles[layer.casefold()] = curve.dxf.handle
            doc.layout().add_spline(
                [(0, 0), (3, 4), (8, 4), (10, 0)], dxfattribs={"layer": "Control"}
            )
            model.add_text("Confirm", dxfattribs={"layer": "Control"})
        doc.saveas(path)
    for left, right, missing, complete in (
        (before, after, "after", "before"),
        (after, before, "before", "after"),
    ):
        data = json.loads(_call(capsys, left, right, "--unit", "ft", "--json").out)
        rows = {r["scope"].casefold(): r for r in data["rows"]}
        assert set(rows) == {"rail", "mixed", "new", "control"}
        for name, amount in (("rail", 10), ("mixed", 6), ("new", 0)):
            row = rows[name]
            assert row["status"] == "review" and row["unit"] == "ft"
            assert row[missing] is None and row["delta"] is None and row[complete] == amount
            assert row[f"{complete}_unmeasured_paths"] == []
            (path_evidence,) = row[f"{missing}_unmeasured_paths"]
            assert (
                path_evidence["entity_type"] == "SPLINE"
                and path_evidence["handle"] == handles[name]
            )
        assert rows["mixed"][f"{missing}_items"][0]["quantity"] == 6
        assert rows["control"]["delta"] == (1 if missing == "after" else -1)


def test_offsetting_floor_changes_keep_source_handles_units_and_historical_review(capsys):
    from cad_dxf_agent.core.takeoff_comparison import compare_takeoff

    pair = Path(__file__).resolve().parents[1] / "fixtures" / "revision" / "floor_changes"
    before, after = pair / "issued.dxf", pair / "revised.dxf"
    feet = compare_takeoff(before, after, unit="ft")
    millimeters = compare_takeoff(before, after, unit="mm")
    floors = [row for row in feet.rows if row.category == "area"]
    metric = [row for row in millimeters.rows if row.category == "area"]
    assert [(r.floor_elevation_mm, r.before, r.after, r.delta) for r in floors] == [
        (0, 100, 120, 20),
        (3657.6, 120, 100, -20),
    ]
    assert [r.status for r in floors] == ["changed", "changed"]
    assert [r.row_id for r in floors] == [r.row_id for r in metric]
    assert [r.delta for r in metric] == pytest.approx([20 * 304.8**2, -20 * 304.8**2])
    for source, side in [(before, "before_items"), (after, "after_items")]:
        entities = list(ezdxf.readfile(source).modelspace())
        assert [[h for item in getattr(r, side) for h in item.entity_handles] for r in floors] == [
            [entities[0].dxf.handle],
            [entities[1].dxf.handle],
        ]
    csv_rows = list(
        csv.DictReader(io.StringIO(_call(capsys, before, after, "--unit", "ft", "--csv").out))
    )
    assert [(r["Scope"], float(r["Delta"])) for r in csv_rows if r["Category"] == "area"] == [
        ("Enclosed area at elevation 0 ft", 20),
        ("Enclosed area at elevation 12 ft", -20),
    ]
    legacy = compare_takeoff(before, after, unit="ft", version=9)
    (old,) = [r for r in legacy.rows if r.category == "area"]
    assert (old.scope, old.before, old.after, old.status) == (
        "Detected room area",
        220,
        220,
        "unchanged",
    )
    assert "floor_elevation_mm" not in old.model_dump()


def test_floor_additions_removals_and_indistinguishable_elevations(tmp_path):
    from cad_dxf_agent.core.takeoff_comparison import compare_takeoff

    before, after = tmp_path / "floor-a.dxf", tmp_path / "floor-b.dxf"

    def make(path, levels):
        doc = ezdxf.new(units=ezdxf.units.MM)
        doc.layers.add("WALLS")
        for elevation in levels:
            doc.modelspace().add_lwpolyline(
                [(0, 0), (1000, 0), (1000, 1000), (0, 1000)],
                close=True,
                dxfattribs={"layer": "WALLS", "elevation": elevation},
            )
        doc.saveas(path)

    make(before, [-3000, 0])
    make(after, [0, 2500])
    rows = [r for r in compare_takeoff(before, after, unit="m").rows if r.category == "area"]
    assert [(r.floor_elevation_mm, r.status, r.delta) for r in rows] == [
        (-3000, "removed", -1),
        (0, "unchanged", 0),
        (2500, "added", 1),
    ]
    make(after, [3000.000000001, 3000.000000002])
    schedule = compare_takeoff(before, after, unit="m")
    (area,) = [r for r in schedule.rows if r.category == "area"]
    assert (area.before, area.after, area.delta, area.status) == (2, None, None, "review")
    assert "cannot be distinguished" in schedule.after.room_warnings[0]
    assert {i.entity_handles[0] for i in area.after_items} == {
        e.dxf.handle for e in ezdxf.readfile(after).modelspace()
    }


def test_mixed_wall_revision_recovers_area_and_replays_original_schedule(tmp_path, capsys):
    seeds = Path(__file__).parents[1] / "fixtures/revision/mixed_wall_paths"
    before, after = (str(seeds / name) for name in ("issued.dxf", "revised.dxf"))
    out = tmp_path / "new.json"
    assert main(["compare-takeoff", before, after, "--unit", "ft", "--output", str(out)]) == 0
    result = json.loads(out.read_bytes())
    row = next(row for row in result["rows"] if row["category"] == "area")
    assert (result["version"], row["before"], row["after"], row["delta"]) == (19, 100, 120, 20)
    assert row["after_items"][0]["entity_handles"] == ["2F", "30", "34"]
    for schedule, delta in ((out, "+20.00"), (seeds / "v11.json", "-100.00")):
        capsys.readouterr()
        assert (
            main(
                ["review-takeoff", str(schedule), "--verify", "--before", before, "--after", after]
            )
            == 0
        )
        assert f"{delta} sq_ft" in capsys.readouterr().out


def test_native_wall_revisions_report_only_real_area_changes(tmp_path):
    from cad_dxf_agent.core.takeoff_comparison import TakeoffComparison, compare_takeoff

    seeds = Path(__file__).parents[1] / "fixtures/revision/native_wall_area"
    before, after = seeds / "issued.dxf", seeds / "revised.dxf"
    old = TakeoffComparison.model_validate_json((seeds / "v12.json").read_bytes())
    assert compare_takeoff(before, after, unit="ft", version=12) == old
    assert next(r for r in old.rows if r.category == "area").delta == 0.36
    for unit, expected in (("ft", 6458.36), ("m", 600.0), ("mm", 600001400.0)):
        row = next(
            r for r in compare_takeoff(before, after, unit=unit).rows if r.category == "area"
        )
        assert (row.before, row.after, row.delta, row.status) == (
            expected,
            expected,
            0,
            "unchanged",
        )
        assert row.after_items[0].entity_handles == ["2F", "30", "31"]
        assert "native wall coordinates" in row.after_items[0].notes

    drawing = ezdxf.readfile(after)
    for e in drawing.modelspace():
        if e.dxftype() == "LWPOLYLINE":
            e.set_points([(x + (1000 if x > 400000 else 0), y) for x, y in e.get_points("xy")])
        elif e.dxf.start.x > 400000:
            e.dxf.start = e.dxf.start + (1000, 0, 0)
    widened = tmp_path / "widened.dxf"
    drawing.saveas(widened)
    area = next(r for r in compare_takeoff(before, widened, unit="mm").rows if r.category == "area")
    assert (area.delta, area.status) == (10000020, "changed")


def test_dxf_table_names_round_once_and_keep_distinct_material_rows(capsys):
    from cad_dxf_agent.core.takeoff_comparison import compare_takeoff

    pair = Path(__file__).resolve().parents[1] / "fixtures/revision/table_names"
    a, b = pair / "issued.dxf", pair / "revised.dxf"
    quantities = {
        "Conduit": (128.51, 128.51, 0),
        "Straße": (10, 15, 5),
        "STRASSE": (20, 15, -5),
        "Valve": (2, 2, 0),
        "Maße": (1, 2, 1),
        "MASSE": (1, 0, -1),
    }
    current = compare_takeoff(a, b, unit="ft")
    rows = {r.scope: r for r in current.rows}
    assert {k: (r.before, r.after, r.delta) for k, r in rows.items()} == quantities
    assert len({r.row_id for r in current.rows}) == len(quantities)
    for reversed_row in compare_takeoff(b, a, unit="ft").rows:
        assert reversed_row.row_id == rows[reversed_row.scope].row_id
        assert reversed_row.delta == -rows[reversed_row.scope].delta

    source = ezdxf.readfile(a).modelspace()
    (conduit,) = rows["Conduit"].before_items
    assert set(conduit.entity_handles) == {
        e.dxf.handle for e in source.query("LINE") if e.dxf.layer.lower() == "conduit"
    }
    assert len(conduit.entity_handles) == 128
    assert main(["takeoff", str(a), "--unit", "ft", "--json"]) == 0
    items = json.loads(capsys.readouterr().out)["items"]
    for category in ("linear", "symbol"):
        found = [i for i in items if i["category"] == category]
        assert len(found) == 3
        for item in found:
            name = item["name"] if category == "symbol" else item["source_layer"]
            assert item["quantity"] == quantities[name][0]
    assert any(i["source_layer"] == "Conduit" and i["quantity"] == 128 for i in items)
    historical = compare_takeoff(a, b, unit="ft", version=13)
    old = {r.scope: r for r in historical.rows}
    assert len(old) == 4 and old["Conduit"].delta == 0.51
    assert old["STRASSE"].delta == old["Maße"].delta == 0


def test_unmeasured_paths_stay_with_their_native_layer(tmp_path):
    from cad_dxf_agent.core.takeoff_comparison import compare_takeoff

    doc = ezdxf.new()
    doc.units = ezdxf.units.FT
    for layer in ("Straße", "STRASSE"):
        doc.layers.new(layer)
        doc.modelspace().add_line((0, 0), (12, 0), dxfattribs={"layer": layer.lower()})
    before = tmp_path / "issued.dxf"
    doc.saveas(before)
    fit = doc.modelspace().add_spline([(1, 0), (2, 2), (4, 2)], dxfattribs={"layer": "straße"})
    after = tmp_path / "revised.dxf"
    doc.saveas(after)
    rows = {r.scope: r for r in compare_takeoff(before, after, unit="ft").rows}
    assert rows["STRASSE"].status == "unchanged" and rows["STRASSE"].after == 12
    review = rows["Straße"]
    assert review.status == "review" and review.after is None
    assert [p.handle for p in review.after_unmeasured_paths] == [fit.dxf.handle]


def test_partitioned_floor_area_is_rounded_after_summing_rooms(capsys):
    from cad_dxf_agent.core.takeoff_comparison import TakeoffComparison, compare_takeoff

    seeds = Path(__file__).parents[1] / "fixtures/revision/partitioned_floors"
    before, after = seeds / "issued.dxf", seeds / "revised.dxf"
    old = TakeoffComparison.model_validate_json((seeds / "v14.json").read_bytes())
    assert compare_takeoff(before, after, unit="ft", version=14) == old
    assert [row.delta for row in old.rows if row.category == "area"] == [-0.08, 9.92]

    for unit, expected in (("ft", (2000.08, 2010.08)), ("m", (185.81, 186.74))):
        schedule = compare_takeoff(before, after, unit=unit)
        ground, upper = (row for row in schedule.rows if row.category == "area")
        assert (ground.before, ground.after, ground.delta, ground.status) == (
            expected[0],
            expected[0],
            0,
            "unchanged",
        )
        assert (upper.before, upper.after, upper.delta, upper.status) == (
            *expected,
            round(expected[1] - expected[0], 2),
            "changed",
        )
        drawings = ezdxf.readfile(after).modelspace()
        for level, row in ((0, ground), (144, upper)):
            assert [item.entity_handles[0] for item in row.after_items] == [
                e.dxf.handle for e in drawings if e.dxf.elevation == level
            ]
            assert len(row.after_items) == 20
            assert round(math.fsum(item.quantity for item in row.after_items), 2) == row.after
    # Standalone room line items retain the two-decimal display contract.
    assert main(["takeoff", str(after), "--unit", "ft", "--json"]) == 0
    standalone = json.loads(capsys.readouterr().out)
    assert sorted(
        item["quantity"] for item in standalone["items"] if item["category"] == "area"
    ) == [*([100.0] * 39), 110.0]


def test_rounding_midpoint_survives_subdivision_and_native_units(tmp_path):
    from cad_dxf_agent.core.takeoff_comparison import TakeoffComparison, compare_takeoff

    seeds = Path(__file__).parents[1] / "fixtures/revision/floor_rounding_tie"
    issued, revised = (seeds / name for name in ("issued.dxf", "revised.dxf"))

    def area(left, right):
        return next(
            row for row in compare_takeoff(left, right, unit="ft").rows if row.category == "area"
        )

    recorded = TakeoffComparison.model_validate_json((seeds / "v15.json").read_bytes())
    assert compare_takeoff(issued, revised, unit="ft", version=15) == recorded
    assert next(r for r in recorded.rows if r.category == "area").delta == 0.01
    for left, right in ((issued, revised), (revised, issued)):
        row = area(left, right)
        assert (row.before, row.after, row.delta, row.status) == (1100.28, 1100.28, 0, "unchanged")
    # Move the outside edge of the last bay. True changes near the midpoint survive.
    for exact, published in [(1100.2851, 1100.29), (1100.2849, 1100.28), (1100.295, 1100.30)]:
        dxf = ezdxf.readfile(revised)
        last = list(dxf.modelspace())[-1]
        vertices = list(last.get_points("xy"))
        edge = max(x for x, y in vertices)
        last.set_points(
            [(exact * 12 / 10 if x == edge else x, y) for x, y in vertices], format="xy"
        )
        path = tmp_path / f"{exact}.dxf"
        dxf.saveas(path)
        row = area(issued, path)
        assert (row.before, row.after, row.delta) == (
            1100.28,
            published,
            round(published - 1100.28, 2),
        )


def test_large_floor_with_unresolvable_hundredths_keeps_native_precision():
    from cad_dxf_agent.core.takeoff_comparison import _sum
    from cad_dxf_agent.models.takeoff_schema import TakeoffCategory, TakeoffReportItem

    quantity = float(2**46) + 0.015625
    item = TakeoffReportItem(
        name="Floor", category=TakeoffCategory.AREA, quantity=quantity, unit="sq_ft"
    )
    assert float(_sum([item], 16)) == quantity


def test_linear_rounding_replays_prior_schedule_and_measures_both_directions(capsys):
    from cad_dxf_agent.core.takeoff_comparison import TakeoffComparison, compare_takeoff

    seed = Path(__file__).parents[1] / "fixtures/revision/linear_rounding_tie"
    issued, revised = seed / "issued.dxf", seed / "revised.dxf"
    saved = TakeoffComparison.model_validate_json((seed / "v16.json").read_bytes())
    assert saved == compare_takeoff(issued, revised, unit="ft", version=16)
    assert saved.rows[0].delta == -0.01
    for left, right in ((issued, revised), (revised, issued)):
        result = json.loads(_call(capsys, left, right, "--unit", "ft", "--json").out)
        (row,) = result["rows"]
        assert (row["before"], row["after"], row["delta"], row["status"]) == (
            10,
            10,
            0,
            "unchanged",
        )
        for path, items in ((left, row["before_items"]), (right, row["after_items"])):
            assert items[0]["entity_handles"] == [
                e.dxf.handle for e in ezdxf.readfile(path).modelspace()
            ]
        assert main(["takeoff", str(left), "--unit", "ft", "--json"]) == 0
        report = json.loads(capsys.readouterr().out)
        assert [item["quantity"] for item in report["items"] if item["category"] == "linear"] == [
            10
        ]


@pytest.mark.parametrize(
    ("feet", "expected"),
    [("10.0049", 10), ("10.0051", 10.01), ("10.015", 10.02), ("3.645", 3.64)],
)
def test_metric_pipe_rounds_only_at_the_output_boundary(tmp_path, feet, expected):
    from decimal import Decimal

    from cad_dxf_agent.core.takeoff_comparison import compare_takeoff

    issued = Path(__file__).parents[1] / "fixtures/revision/linear_rounding_tie/issued.dxf"
    revised = tmp_path / "revised.dxf"
    doc = ezdxf.new(units=ezdxf.units.MM)
    doc.modelspace().add_line(
        (0, 0), (float(Decimal(feet) * Decimal("304.8")), 0), dxfattribs={"layer": "PIPE"}
    )
    doc.saveas(revised)
    (row,) = compare_takeoff(issued, revised, unit="ft").rows
    assert (row.before, row.after, row.delta) == (10, expected, round(expected - 10, 2))


def test_small_contributions_survive_large_first_segment(tmp_path):
    from cad_dxf_agent.core.takeoff_comparison import compare_takeoff

    paths = []
    # Individually these paths fall below half an ULP of the long segment.
    lengths = [100000.004999999, *([0.000000000005] * 400)]
    for name, order in (("long-first", lengths), ("long-last", reversed(lengths))):
        doc = ezdxf.new(units=ezdxf.units.FT)
        for i, length in enumerate(order):
            doc.modelspace().add_line((0, i), (length, i), dxfattribs={"layer": "PIPE"})
        path = tmp_path / f"{name}.dxf"
        doc.saveas(path)
        paths.append(path)
    (row,) = compare_takeoff(*paths, unit="ft").rows
    assert (row.before, row.after, row.delta) == (100000.01, 100000.01, 0)


def test_confirmed_baseline_replays_with_native_revision_and_csv_evidence(tmp_path, capsys):
    from cad_dxf_agent.core.takeoff_review import load_review, verified_source_drawings

    before, after = tmp_path / "issued.dxf", tmp_path / "revised.dxf"
    for path, unit, length in ((before, 0, 1000), (after, ezdxf.units.M, 1.2)):
        doc = ezdxf.new()
        doc.units = unit
        doc.modelspace().add_line((0, 0), (length, 0))
        doc.saveas(path)
    digest = hashlib.sha256(before.read_bytes()).hexdigest()
    basis = "= dimension A1 reads 1000 mm across 1000 model units"
    args = ["--unit", "m", "--before-unit", "mm", "--before-unit-basis", basis]
    schedule = tmp_path / "schedule.json"
    _call(capsys, before, after, *args, "--output", str(schedule))
    data = json.loads(schedule.read_bytes())
    assert data["version"] == 19
    assert data["before"]["unit_confirmation"] == {"basis": basis, "unit": "mm"}
    assert data["before"]["sha256"] == digest and "unit_confirmation" not in data["after"]
    assert data["rows"][0]["delta"] == 0.2
    review = load_review(schedule)
    with verified_source_drawings(review, before, after):
        pass
    row = next(csv.DictReader(io.StringIO(_call(capsys, before, after, *args, "--csv").out)))
    assert row["Before unit basis"] == "'" + basis and row["After unit basis"] == "DXF $INSUNITS"
    assert hashlib.sha256(before.read_bytes()).hexdigest() == digest
    before.write_bytes(after.read_bytes())
    with (
        pytest.raises(ValueError, match="source hash differs"),
        verified_source_drawings(review, before, after),
    ):
        pass


@pytest.mark.parametrize(
    ("header", "pdf", "basis", "expected"),
    [
        (4, False, "ruler", "missing or zero"),
        (99, False, "ruler", "missing or zero"),
        (0, True, "ruler", "PDF extraction scope"),
        (0, False, "   ", "both --before-unit"),
    ],
)
def test_confirmation_cannot_replace_declared_units_or_pdf_calibration(
    tmp_path, capsys, header, pdf, basis, expected
):
    path = tmp_path / "drawing.dxf"
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = header
    if pdf:
        doc.ezdxf_metadata()[PDF_IMPORT_SCOPE_KEY] = "partial"
    doc.saveas(path)
    assert (
        main(
            [
                "compare-takeoff",
                str(path),
                str(path),
                "--unit",
                "m",
                "--before-unit",
                "mm",
                "--before-unit-basis",
                basis,
                "--json",
            ]
        )
        == 2
    )
    result = capsys.readouterr()
    assert expected in result.err and not result.out
