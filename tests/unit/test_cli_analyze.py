"""Tests for the cad-analyze headless analysis CLI.

Every subcommand must run on a real DXF with no LLM/API key, exit cleanly, and
emit valid JSON under --json (the contract the Claude Code skill depends on).
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
from itertools import pairwise

import ezdxf
import pytest

from cad_dxf_agent.cli.analyze import build_parser, main
from tests.helpers.dxf_factory import create_structural_drawing


def _run(argv: list[str]) -> tuple[int, str]:
    """Run cad-analyze, capturing exit code + stdout."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = main(argv)
    return code, buf.getvalue()


@pytest.fixture
def dxf(tmp_path):
    return str(create_structural_drawing(tmp_path))


class TestAnalyzeJsonOutput:
    @pytest.mark.parametrize("cmd", ["health", "takeoff", "summary", "rfi", "zones"])
    def test_subcommand_emits_valid_json_and_exits_zero(self, cmd, dxf):
        code, out = _run([cmd, dxf, "--json"])
        assert code == 0
        parsed = json.loads(out)  # raises if not valid JSON
        assert isinstance(parsed, dict)

    def test_compliance_emits_valid_json(self, dxf):
        code, out = _run(["compliance", dxf, "--json"])
        assert code in (0, 1)  # 1 = violations present, still valid output
        data = json.loads(out)
        assert data["profile_name"]
        assert "findings" in data

    def test_compliance_profile_flag_is_honored(self, dxf):
        _, out = _run(["compliance", dxf, "--profile", "ibc-2021", "--json"])
        data = json.loads(out)
        assert "ibc" in data["profile_name"].lower()

    def test_unknown_compliance_profile_is_rejected_by_parser(self):
        with pytest.raises(SystemExit) as exc:
            build_parser().parse_args(["compliance", "drawing.dxf", "--profile", "custom"])
        assert exc.value.code == 2

    def test_zones_tolerance_flag_accepted(self, dxf):
        code, out = _run(["zones", dxf, "--tolerance", "1.0", "--json"])
        assert code == 0
        assert isinstance(json.loads(out), dict)


class TestAnalyzeTextOutput:
    def test_text_mode_prints_title_and_fields(self, dxf):
        code, out = _run(["health", dxf])
        assert code == 0
        assert out.startswith("# Drawing Health")
        assert "score" in out


class TestTakeoffExport:
    @pytest.mark.parametrize(("insunits", "side"), [(2, 10), (4, 3048)])
    def test_physical_room_and_spreadsheet_export(self, tmp_path, insunits, side):
        doc = ezdxf.new()
        doc.units = insunits
        walls = doc.modelspace()
        doc.layers.add("Walls, East")
        walls.add_lwpolyline(
            [(0, 0), (side, 0), (side, side), (0, side)],
            close=True,
            dxfattribs={"layer": "Walls, East", "elevation": side / 2},
        )
        doc.blocks.new("+Fixture")
        walls.add_blockref("+Fixture", (0, 0))
        doc.layouts.new("Print").add_line((0, 0), (200, 0))
        path = str(tmp_path / "room.dxf")
        doc.saveas(path)

        args = ["takeoff", path, "--unit", "ft"]
        code, output = _run([*args, "--json"])
        assert code == 0
        report = json.loads(output)
        assert report["entity_count"] == 2
        items = {item["category"]: item for item in report["items"]}
        assert (items["linear"]["quantity"], items["linear"]["unit"]) == (40, "ft")
        assert (items["area"]["quantity"], items["area"]["unit"]) == (100, "sq_ft")
        assert items["area"]["name"].startswith("Room (")
        assert items["area"]["notes"] == (
            "Perimeter: 40.0 ft, floor elevation 5 ft, type basis: area_sq_ft"
        )
        assert (items["symbol"]["quantity"], items["symbol"]["unit"]) == (1, "ea")

        code, output = _run([*args, "--csv"])
        assert code == 0
        table = {row["Category"]: row for row in csv.DictReader(io.StringIO(output))}
        assert table["area"]["Notes"] == items["area"]["notes"]
        assert table["linear"]["Layer"] == "Walls, East"
        assert table["symbol"]["Name"] == "'+Fixture"
        for category, row in table.items():
            assert float(row["Quantity"]) == items[category]["quantity"]
            assert row["Unit"] == items[category]["unit"]
        _, native = _run(["takeoff", path, "--json"])
        assert json.loads(native)["entity_count"] == 3

    @pytest.mark.parametrize(("units", "scale"), [(2, 1), (4, 304.8)])
    def test_physical_room_tolerance_for_open_walls(self, tmp_path, units, scale):
        doc = ezdxf.new(units=units)
        vertices = [(0.1, 0), (10, 0), (10, 10), (0, 10), (0, 0)]
        for start, end in pairwise(vertices):
            doc.modelspace().add_line(
                (start[0] * scale, start[1] * scale), (end[0] * scale, end[1] * scale)
            )
        path = str(tmp_path / "open-wall.dxf")
        doc.saveas(path)

        def takeoff(*options):
            code, output = _run(["takeoff", path, *options, "--json"])
            assert code == 0
            return json.loads(output)

        physical = takeoff("--unit", "ft")
        assert physical["zone_count"] == 0
        assert [item["quantity"] for item in physical["items"] if item["category"] == "linear"] == [
            39.9
        ]
        assert physical == takeoff("--unit", "ft", "--join-mm", "0.5")
        assert takeoff("--unit", "ft", "--join-mm", "152.4")["zone_count"] == 1
        assert takeoff()["zone_count"] == (1 if units == 2 else 0)

    def test_conversion_precedes_display_rounding(self, tmp_path):
        doc = ezdxf.new()
        doc.units = 6
        doc.modelspace().add_line((0, 0), (0.004, 0))
        path = str(tmp_path / "small.dxf")
        doc.saveas(path)
        _, output = _run(["takeoff", path, "--unit", "mm", "--json"])
        assert json.loads(output)["items"][0]["quantity"] == 4

    def test_physical_unit_requires_known_input_scale(self, tmp_path, capsys):
        doc = ezdxf.new()
        doc.units = 0
        path = str(tmp_path / "unitless.dxf")
        doc.saveas(path)
        assert _run(["takeoff", path, "--unit", "ft", "--csv"]) == (2, "")
        assert "$INSUNITS" in capsys.readouterr().err
        code, output = _run(["takeoff", path, "--csv"])
        assert code == 0
        assert list(csv.reader(io.StringIO(output))) == [
            ["Category", "Name", "Quantity", "Unit", "Layer", "Zone", "Notes"]
        ]

    def test_export_formats_are_mutually_exclusive(self):
        with pytest.raises(SystemExit) as exc:
            build_parser().parse_args(["takeoff", "file.dxf", "--csv", "--json"])
        assert exc.value.code == 2


class TestAnalyzeErrors:
    def test_missing_file_exits_2(self):
        with pytest.raises(SystemExit) as exc:
            _run(["health", "/no/such/file.dxf", "--json"])
        assert exc.value.code == 2

    def test_invalid_dxf_exits_2_without_a_traceback(self, tmp_path, capsys):
        invalid_dxf = tmp_path / "invalid.dxf"
        invalid_dxf.write_text("not a DXF", encoding="utf-8")

        with pytest.raises(SystemExit) as exc:
            _run(["health", str(invalid_dxf), "--json"])

        assert exc.value.code == 2
        assert "unable to read DXF" in capsys.readouterr().err

    def test_no_subcommand_errors(self):
        # argparse with required subparser exits 2 on no command
        with pytest.raises(SystemExit) as exc:
            build_parser().parse_args([])
        assert exc.value.code == 2

    def test_version_flag(self):
        with pytest.raises(SystemExit) as exc:
            build_parser().parse_args(["--version"])
        assert exc.value.code == 0


def test_standalone_incomplete_linear_layers_keep_handles_and_export_blank(tmp_path, capsys):
    doc = ezdxf.new(units=ezdxf.units.FT)
    for name in ("Rail", "Curved", "Control"):
        doc.layers.add(name)
    model = doc.modelspace()
    measured = [
        model.add_line((i, 1), (i + 1, 1), dxfattribs={"layer": "Rail"}).dxf.handle
        for i in range(24)
    ]
    fit = [(0, 0), (1, 2), (3, 1), (4, 0)]
    spline = model.add_spline(fit, dxfattribs={"layer": "RAIL"})
    only = model.add_spline(fit, dxfattribs={"layer": "Curved"})
    model.add_line((0, 5), (9, 5), dxfattribs={"layer": "Control"})
    paper = doc.layout().add_spline(fit, dxfattribs={"layer": "Control"})
    path = str(tmp_path / "partial.dxf")
    doc.saveas(path)

    code, raw = _run(["takeoff", path, "--unit", "ft", "--json"])
    assert code == 0
    result = json.loads(raw)
    rows = {r["source_layer"].casefold(): r for r in result["items"] if r["category"] == "linear"}
    assert set(rows) == {"rail", "curved", "control"}
    assert rows["rail"]["source_layer"] == "Rail"
    assert rows["control"]["quantity"] == 9
    for key, handle in (("rail", spline.dxf.handle), ("curved", only.dxf.handle)):
        assert rows[key]["quantity"] is None and rows[key]["unit"] == "ft"
        assert [p["handle"] for p in rows[key]["unmeasured_paths"]] == [handle]
    (portion,) = rows["rail"]["measured_items"]
    assert portion["quantity"] == 24 and portion["entity_handles"] == measured
    assert rows["curved"]["measured_items"] == []
    code, raw = _run(["takeoff", path, "--unit", "ft", "--csv"])
    table = {
        r["Layer"].casefold(): r
        for r in csv.DictReader(io.StringIO(raw))
        if r["Category"] == "linear"
    }
    assert code == 0 and table["control"]["Quantity"] == "9.00"
    assert table["rail"]["Layer"] == "Rail"
    for key in ("rail", "curved"):
        assert table[key]["Quantity"] == "" and "1 SPLINE" in table[key]["Notes"]
    assert "Length unavailable" in capsys.readouterr().err
    code, raw = _run(["takeoff", path, "--unit", "ft"])
    assert code == 0 and "Length unavailable" in raw
    assert "Rail: Length unavailable" in capsys.readouterr().err
    code, raw = _run(["takeoff", path, "--json"])
    native = next(
        r
        for r in json.loads(raw)["items"]
        if r["category"] == "linear" and r["source_layer"] == "Control"
    )
    assert code == 0 and native["quantity"] is None
    assert native["unmeasured_paths"][0]["handle"] == paper.dxf.handle
