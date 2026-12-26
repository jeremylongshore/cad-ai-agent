import hashlib
import json

import pdfplumber
import pypdfium2 as pdfium
import pytest
from fpdf import FPDF
from pydantic import ValidationError

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.pdf_measure import (
    AreaMeasurement,
    CalibrationSet,
    open_pdf_page,
    parse_reference_distance,
)


@pytest.fixture
def plans(tmp_path):
    path = tmp_path / "scales.pdf"
    pdf = FPDF(unit="pt", format=(200, 300), orientation="L")
    for _ in range(2):
        pdf.add_page()
        pdf.set_font("Helvetica", size=8)
        for x, length, y, label in [
            (10, 60, 30, "2 inches"),
            (10, 90, 70, "3 inches"),
            (160, 40, 30, "100 mm"),
            (160, 80, 70, "200 mm"),
        ]:
            pdf.line(x, y, x + length, y)
            pdf.text(x, y - 3, label)
    pdf.output(path)
    return path


def calibrate(
    path, output, viewport=(0, 0, 140, 140), line=(10, 30, 70, 30), distance=2, unit="in", extra=()
):
    args = [
        "calibrate-pdf",
        str(path),
        "--output",
        str(output),
        "--distance",
        str(distance),
        "--unit",
        unit,
        "--viewport",
        *map(str, viewport),
        "--reference",
        *map(str, line),
    ]
    return main([*args, *extra])


def measure(path, scales, line=(10, 70, 100, 70), unit="in", page=1):
    return main(
        [
            "measure-pdf",
            str(path),
            "--page",
            str(page),
            "--calibration",
            str(scales),
            "--line",
            *map(str, line),
            "--unit",
            unit,
            "--json",
        ]
    )


def test_labeled_vector_lengths_mixed_units_and_evidence(plans, tmp_path, capsys):
    first, both = tmp_path / "first.json", tmp_path / "both.json"
    original = plans.read_bytes()
    with pdfplumber.open(plans) as pdf:
        page = pdf.pages[0]
        endpoints = [(e["x0"], e["top"], e["x1"], e["bottom"]) for e in page.lines]
        assert {"inches", "mm"} <= set(page.extract_text().split())
    assert calibrate(plans, first, line=endpoints[0]) == 0
    assert (
        calibrate(
            plans, both, (150, 0, 290, 140), endpoints[2], 100, "mm", ("--extend", str(first))
        )
        == 0
    )
    capsys.readouterr()
    for line, unit, expected in [
        (endpoints[1], "in", 3),
        (endpoints[1], "mm", 76.2),
        (endpoints[3], "mm", 200),
        (endpoints[3], "in", 200 / 25.4),
    ]:
        assert measure(plans, both, line, unit) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["physical_length"] == pytest.approx(expected, rel=0.01)
        assert result["unit"] == unit
        assert result["frame"]["source_sha256"] == hashlib.sha256(original).hexdigest()
        assert len(result["calibrations"]) == 1
    assert plans.read_bytes() == original
    assert len(CalibrationSet.model_validate_json(both.read_bytes()).viewports) == 2


def test_no_length_when_segment_enters_conflicting_inset(plans, tmp_path, capsys):
    first, both = tmp_path / "first", tmp_path / "both"
    assert calibrate(plans, first) == 0
    assert (
        calibrate(
            plans, both, (45, 40, 65, 80), (45, 50, 55, 50), 40, "mm", ("--extend", str(first))
        )
        == 0
    )
    capsys.readouterr()
    assert measure(plans, both) == 2
    captured = capsys.readouterr()
    assert "conflicting" in captured.err
    assert not captured.out


@pytest.mark.parametrize(
    ("line", "page", "message"),
    [
        ((0, 10, 200, 10), 1, "whole measurement"),
        ((180, 10, 190, 20), 1, "whole measurement"),
        ((10, 10, 20, 20), 2, "no confirmed viewport"),
        ((10, 10, 10, 10), 1, "distinct"),
        ((-1, 10, 20, 20), 1, "inside"),
        ((10, 10, "nan", 20), 1, "inside"),
        ((10, 10, 20, 20), 3, "exceeds"),
    ],
)
def test_abstain(plans, tmp_path, capsys, line, page, message):
    record = tmp_path / "scale.json"
    assert calibrate(plans, record) == 0
    capsys.readouterr()
    assert measure(plans, record, line, page=page) == 2
    captured = capsys.readouterr()
    assert message in captured.err
    assert not captured.out


@pytest.mark.parametrize(
    ("text", "unit", "expected"),
    [
        ("12'-6 1/2\"", "in", 150.5),
        ("12′-6½″", "ft", 150.5 / 12),
        ("12’ 6-1/2”", "mm", 3822.7),
        ("½″", "cm", 1.27),
        ("6 1/2", "ft", 6.5),
        ("¾", "m", 0.75),
        ("1-1/8", "in", 1.125),
        ("12 3/8″", "in", 12.375),
        ("1⁄8″", "in", 0.125),
        ("2.5′", "yd", 2.5 / 3),
        ("1′-0″", "m", 0.3048),
        (".75″", "in", 0.75),
        ("1.4e2", "mm", 140),
        ("2 400 mm", "m", 2.4),
        ("240cm", "m", 2.4),
        ("1\u202f200\u2009000.5 mm", "mm", 1200000.5),
        ("2\u00a0400 mm", "cm", 240),
        ("0.3048 m", "ft", 1),
        ("1½ ft", "in", 18),
        ("4-3/4 in", "mm", 120.65),
        ("2 yd", "ft", 6),
    ],
)
def test_reference_dimension_in_selected_unit(text, unit, expected):
    assert parse_reference_distance(text, unit) == pytest.approx(expected)


@pytest.mark.parametrize(
    "text",
    [
        "2,400 mm",
        "2 40 mm",
        "1 ft 2 in",
        "1′ in",
        "5″ mm",
        "1 m mm",
        "1:100 m",
        "1 1/0 mm",
        "0 mm",
        "2 Mm",
        "4 mm²",
        "12′-6 1/0″",
        "12-6",
        "1/4″ = 1′-0″",
        "12′-6",
        "12′-",
        "12′--6″",
        "2′-4′",
        "6½1″",
        "4 2″",
        "-1″",
        "0′-0″",
        "NaN",
        "1e500",
    ],
)
def test_invalid_reference_dimension_requires_correction(text):
    with pytest.raises(ValueError):
        parse_reference_distance(text, "ft")


def test_printed_reference_exports_the_same_calibration_as_decimal(plans, tmp_path):
    printed, decimal = tmp_path / "printed.json", tmp_path / "decimal.json"
    assert calibrate(plans, printed, distance="12′-6 ½″", unit="in") == 0
    assert calibrate(plans, decimal, distance=150.5, unit="in") == 0
    assert printed.read_bytes() == decimal.read_bytes()
    assert json.loads(printed.read_bytes())["viewports"][0]["distance"] == 150.5


def test_metric_reference_is_identical_to_an_explicit_selected_unit_calibration(plans, tmp_path):
    reference = tmp_path / "decimal.json"
    assert calibrate(plans, reference, distance=2.4, unit="m") == 0
    for i, label in enumerate(("2 400 mm", "240 cm", "2.4 m")):
        actual = tmp_path / f"label-{i}.json"
        assert calibrate(plans, actual, distance=label, unit="m") == 0
        assert actual.read_bytes() == reference.read_bytes()


def test_changed_source_stale_or_invalid_record_and_collision(plans, tmp_path, capsys):
    file = tmp_path / "calibration.json"
    assert calibrate(plans, file) == 0
    saved = file.read_bytes()
    assert calibrate(plans, file, distance=4) == 2
    assert file.read_bytes() == saved
    plans.write_bytes(plans.read_bytes() + b"\n")
    capsys.readouterr()
    assert measure(plans, file) == 2
    assert "different source revision" in capsys.readouterr().err
    file.write_text('{"schema_version":2}')
    assert measure(plans, file) == 2
    assert "schema_version" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("viewport", "line", "distance"),
    [
        ((0, 0, 2000, 100), (10, 10, 20, 10), 20),
        ((0, 0, 100, 100), (10, 10, 10, 10), 20),
        ((0, 0, 100, 100), (10, 10, 200, 10), 20),
        ((0, 0, 100, 100), (10, 10, 20, 10), "inf"),
        ((0, 0, 100, 100), (10, 10, 20, 10), 0),
    ],
)
def test_invalid_calibration_never_published(plans, tmp_path, viewport, line, distance):
    dest = tmp_path / "bad.json"
    assert calibrate(plans, dest, viewport, line, distance) == 2
    assert not dest.exists()


def test_rotated_crop_in_display_coordinates(plans, tmp_path, capsys):
    path, record = tmp_path / "rotate.pdf", tmp_path / "rotation.json"
    with pdfium.PdfDocument(plans) as doc:
        page = doc[0]
        page.set_cropbox(5, 95, 145, 195)
        page.set_rotation(90)
        page.close()
        doc.save(path)
    with open_pdf_page(path, 1) as (frame, _):
        assert (frame.width, frame.height) == (100, 140)
    # Original x runs down the display after clockwise rotation.
    assert calibrate(path, record, (0, 0, 100, 140), (75, 5, 75, 65)) == 0
    capsys.readouterr()
    assert measure(path, record, (35, 5, 35, 95)) == 0
    assert json.loads(capsys.readouterr().out)["physical_length"] == pytest.approx(3)
    assert trace(path, record, [(35, 5), (75, 5), (75, 95), (35, 95)], unit="in") == 0
    area = json.loads(capsys.readouterr().out)
    assert area["physical_area"] == pytest.approx(4)
    assert (area["frame"]["width"], area["frame"]["height"]) == (100, 140)
    assert route(path, record, [(35, 5), (75, 5), (75, 95)], unit="in") == 0
    traced = json.loads(capsys.readouterr().out)
    assert traced["segment_lengths"] == pytest.approx([4 / 3, 3])
    assert traced["frame"] == area["frame"]


def test_pdf_conversion_keeps_paper_geometry_unitless(plans, tmp_path):
    import ezdxf

    from cad_dxf_agent.core.converter import convert_to_dxf
    from cad_dxf_agent.core.dxf_reader import load_dxf
    from cad_dxf_agent.models.cad_schema import DrawingUnit

    result = convert_to_dxf(plans, output_dir=tmp_path)
    assert result.success
    assert "unitless" in " ".join(result.warnings)
    assert ezdxf.readfile(result.output_path).header["$INSUNITS"] == 0
    assert load_dxf(result.output_path).drawing_unit == DrawingUnit.UNITLESS


def test_overlapping_references_agree_after_unit_conversion(plans, tmp_path, capsys):
    first, both = tmp_path / "us.json", tmp_path / "combined.json"
    assert calibrate(plans, first) == 0
    assert calibrate(plans, both, distance=50.8, unit="mm", extra=("--extend", str(first))) == 0
    capsys.readouterr()
    assert measure(plans, both) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["physical_length"] == pytest.approx(3)
    assert len(result["calibrations"]) == 2


def trace(path, scales, vertices, unit="ft", page=1, evidence=True, openings=()):
    args = [
        "measure-area-pdf",
        str(path),
        "--calibration",
        str(scales),
        "--unit",
        unit,
        "--page",
        str(page),
    ]
    for x, y in vertices:
        args.extend(["--vertex", str(x), str(y)])
    for coords in openings:
        args.extend(["--opening", *map(str, coords)])
    return main([*args, "--json"] if evidence else args)


def test_concave_area_and_source_evidence(plans, tmp_path, capsys):
    scale = tmp_path / "scale.json"
    original = plans.read_bytes()
    assert calibrate(plans, scale, unit="ft") == 0
    capsys.readouterr()
    outline = [(10, 10), (100, 10), (100, 40), (70, 40), (70, 70), (10, 70)]
    assert trace(plans, scale, outline) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["physical_area"] == pytest.approx(5)
    assert report["gross_area"] == report["physical_area"]
    assert report["deducted_area"] == 0 and report["openings"] == []
    assert report["unit"] == "ft2"
    assert report["vertices"] == [list(p) for p in outline]
    assert report["frame"]["source_sha256"] == hashlib.sha256(original).hexdigest()
    assert report["frame"]["page"] == 1
    assert report["calibrations"] == json.loads(scale.read_bytes())["viewports"]
    assert trace(plans, scale, [outline[0], *reversed(outline)], unit="m", evidence=False) == 0
    assert capsys.readouterr().out.strip() == "0.4645152 m2"
    assert plans.read_bytes() == original


def test_read_archived_perimeter_only_measurement(plans, tmp_path):
    scale = tmp_path / "scale.json"
    assert calibrate(plans, scale, unit="ft") == 0
    records = json.loads(scale.read_bytes())["viewports"]
    archived = {
        "frame": records[0]["frame"],
        "vertices": [[10, 10], [70, 10], [70, 40], [10, 40]],
        "physical_area": 2.0,
        "unit": "ft2",
        "calibrations": records,
    }
    recovered = AreaMeasurement.model_validate_json(json.dumps(archived))
    expected = {**archived, "gross_area": 2.0, "deducted_area": 0.0, "openings": []}
    assert json.loads(recovered.model_dump_json()) == expected
    assert AreaMeasurement.model_validate_json(recovered.model_dump_json()) == recovered
    for missing in ("gross_area", "deducted_area", "openings"):
        partial = expected.copy()
        del partial[missing]
        with pytest.raises(ValidationError) as error:
            AreaMeasurement.model_validate(partial)
        assert error.value.errors()[0]["loc"] == (missing,)


def test_area_checks_entire_filled_region_for_insets(plans, tmp_path, capsys):
    first, both = tmp_path / "first", tmp_path / "both"
    assert calibrate(plans, first) == 0
    assert (
        calibrate(
            plans, both, (45, 45, 55, 55), (45, 50, 55, 50), 40, "mm", ("--extend", str(first))
        )
        == 0
    )
    capsys.readouterr()
    assert trace(plans, both, [(0, 0), (100, 0), (100, 100), (0, 100)]) == 2
    captured = capsys.readouterr()
    assert "conflicting" in captured.err and not captured.out
    assert (
        trace(
            plans,
            both,
            [(0, 0), (100, 0), (100, 100), (0, 100)],
            openings=[(40, 40, 60, 40, 60, 60, 40, 60)],
        )
        == 2
    )
    captured = capsys.readouterr()
    assert "conflicting" in captured.err and not captured.out
    # The same inset is wholly outside the filled part of this L.
    assert trace(plans, both, [(0, 0), (100, 0), (100, 20), (20, 20), (20, 100), (0, 100)]) == 0
    assert len(json.loads(capsys.readouterr().out)["calibrations"]) == 1


@pytest.mark.parametrize(
    ("vertices", "message"),
    [
        ([(1, 1), (2, 2)], "three distinct"),
        ([(0, 0), (40, 40), (40, 0), (0, 40)], "non-self-intersecting"),
        ([(0, 0), (10, 10), (20, 20)], "positive area"),
        ([(0, 0), (10, 10), (-1, 20)], "inside"),
        ([(0, 0), (10, 10), (10, "nan")], "inside"),
        ([(0, 0), (10, 10), (145, 20)], "whole measurement"),
    ],
)
def test_invalid_area_has_no_quantity(plans, tmp_path, capsys, vertices, message):
    record = tmp_path / "scale"
    assert calibrate(plans, record) == 0
    capsys.readouterr()
    assert trace(plans, record, vertices) == 2
    captured = capsys.readouterr()
    assert message in captured.err and not captured.out


def test_area_rejects_another_page_or_source_revision(plans, tmp_path, capsys):
    record = tmp_path / "scale"
    outline = [(10, 10), (40, 10), (10, 70)]
    assert calibrate(plans, record) == 0
    capsys.readouterr()
    assert trace(plans, record, outline, page=2) == 2
    assert "no confirmed viewport" in capsys.readouterr().err
    plans.write_bytes(plans.read_bytes() + b"\n")
    assert trace(plans, record, outline) == 2
    assert "different source revision" in capsys.readouterr().err


SLAB = [(5, 5), (125, 5), (125, 95), (5, 95)]
SHAFT = (15, 15, 45, 15, 45, 45, 15, 45)
STAIRS = (65, 45, 65, 75, 95, 75, 95, 45, 65, 45)


def test_example_takeoff_matches_the_printed_sheet(tmp_path, capsys):
    sheet, scale = tmp_path / "slab.pdf", tmp_path / "scale.json"
    assert main(["example", "--pdf-sheet", str(sheet)]) == 0
    with pdfplumber.open(sheet) as pdf:
        page = pdf.pages[0]
        labels = page.extract_text()
        assert all(label in labels for label in ("40 ft", "30 ft", "6 x 10 ft", "4 x 5 ft"))
        assert [(r["x0"], r["top"], r["x1"], r["bottom"]) for r in page.rects] == [
            (100, 120, 500, 420),
            (170, 180, 230, 280),
            (385, 295, 425, 345),
        ]
    assert calibrate(sheet, scale, (50, 80, 520, 440), (100, 94, 500, 94), 40, "ft") == 0
    capsys.readouterr()
    assert (
        trace(
            sheet,
            scale,
            [(100, 120), (500, 120), (500, 420), (100, 420)],
            openings=[
                (170, 180, 230, 180, 230, 280, 170, 280),
                (385, 295, 425, 295, 425, 345, 385, 345),
            ],
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["unit"] == "ft2" and report["gross_area"] == 1200
    assert [item["physical_area"] for item in report["openings"]] == [60, 20]
    assert report["deducted_area"] == 80 and report["physical_area"] == 1120
    assert report["frame"]["source_sha256"] == hashlib.sha256(sheet.read_bytes()).hexdigest()


def test_net_area_and_itemized_deductions(plans, tmp_path, capsys):
    scale = tmp_path / "calibration.json"
    original = plans.read_bytes()
    assert calibrate(plans, scale, unit="ft") == 0
    calibration = scale.read_bytes()
    capsys.readouterr()
    for unit, factor in [("ft", 1), ("m", 0.3048**2)]:
        assert trace(plans, scale, SLAB, unit=unit, openings=[SHAFT, STAIRS]) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["unit"] == f"{unit}2"
        assert result["physical_area"] == pytest.approx(10 * factor)
        assert result["gross_area"] == pytest.approx(12 * factor)
        assert result["deducted_area"] == pytest.approx(2 * factor)
        assert [o["physical_area"] for o in result["openings"]] == pytest.approx([factor, factor])
        assert [o["vertices"] for o in result["openings"]] == [
            [[15, 15], [45, 15], [45, 45], [15, 45]],
            [[65, 45], [65, 75], [95, 75], [95, 45]],
        ]
        assert result["frame"]["source_sha256"] == hashlib.sha256(original).hexdigest()
        assert result["calibrations"] == json.loads(calibration)["viewports"]
    assert trace(plans, scale, SLAB, evidence=False, openings=[SHAFT, STAIRS]) == 0
    assert capsys.readouterr().out.strip() == "10 ft2 net (12 ft2 gross, 2 ft2 deducted)"
    assert plans.read_bytes() == original and scale.read_bytes() == calibration


@pytest.mark.parametrize(
    ("openings", "error"),
    [
        ([(15, 15, 45, 15, 45)], "complete X Y pairs"),
        ([(15, 15, 45, 15, "nan", 45)], "displayed crop"),
        ([(15, 15, 45, 45, 15, 45, 45, 15)], "non-self-intersecting"),
        ([(5, 15, 25, 15, 25, 45, 5, 45)], "strictly inside"),
        ([(2, 15, 25, 15, 25, 45)], "strictly inside"),
        ([SHAFT, SHAFT], "1 and 2 overlap or touch"),
        ([SHAFT, (20, 20, 30, 20, 30, 30)], "1 and 2 overlap or touch"),
        ([SHAFT, (30, 30, 60, 30, 60, 60)], "1 and 2 overlap or touch"),
        ([SHAFT, (45, 45, 60, 45, 60, 60)], "1 and 2 overlap or touch"),
    ],
)
def test_invalid_opening_emits_no_quantity(plans, tmp_path, capsys, openings, error):
    scale = tmp_path / "calibration.json"
    assert calibrate(plans, scale) == 0
    capsys.readouterr()
    assert trace(plans, scale, SLAB, openings=openings) == 2
    output = capsys.readouterr()
    assert error in output.err and not output.out


def test_opening_cannot_cut_across_a_concave_perimeter(plans, tmp_path, capsys):
    scale = tmp_path / "calibration.json"
    assert calibrate(plans, scale) == 0
    capsys.readouterr()
    exterior = [(0, 0), (100, 0), (100, 20), (20, 20), (20, 100), (0, 100)]
    # All three vertices lie inside the L, but the diagonal crosses its recess.
    assert trace(plans, scale, exterior, openings=[(5, 5, 90, 10, 10, 90)]) == 2
    output = capsys.readouterr()
    assert "strictly inside" in output.err and not output.out


@pytest.mark.parametrize("cancel", [False, True])
def test_pick_two_openings_in_context(plans, tmp_path, capsys, monkeypatch, cancel):
    scale = tmp_path / "calibration.json"
    assert calibrate(plans, scale, unit="ft") == 0
    capsys.readouterr()
    prompts = []

    def pick(page, frame, prompt, regions, *, polygon, outlines):
        assert polygon and regions and outlines[0] == SLAB
        prompts.append(prompt)
        if len(prompts) == 1:
            assert len(outlines) == 1
            return SHAFT
        assert outlines[1] == list(zip(SHAFT[::2], SHAFT[1::2], strict=True))
        if cancel:
            raise ValueError("point selection cancelled")
        return STAIRS

    monkeypatch.setattr("cad_dxf_agent.cli.pdf_measure.pick_pdf_points", pick)
    assert trace(plans, scale, SLAB, openings=[(), ()]) == (2 if cancel else 0)
    output = capsys.readouterr()
    assert len(prompts) == 2 and "opening 2" in prompts[-1]
    if cancel:
        assert "cancelled" in output.err and not output.out
    else:
        assert json.loads(output.out)["physical_area"] == pytest.approx(10)


def route(source, calibration, vertices, *, unit="ft", evidence=True):
    args = ["measure-path-pdf", str(source), "--calibration", str(calibration), "--unit", unit]
    for x, y in vertices:
        args.extend(["--vertex", str(x), str(y)])
    return main([*args, "--json"] if evidence else args)


def test_bent_path_retains_each_leg_and_calibration(plans, tmp_path, capsys):
    scale = tmp_path / "reference.json"
    vertices = [(40, 40), (40, 70), (80, 70)]
    assert calibrate(plans, scale, distance=6, unit="ft") == 0
    original = plans.read_bytes()
    capsys.readouterr()
    assert route(plans, scale, vertices, unit="mm") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["physical_length"] == pytest.approx(2133.6)
    assert data["segment_lengths"] == pytest.approx([914.4, 1219.2])
    assert data["unit"] == "mm" and data["vertices"] == [list(p) for p in vertices]
    assert data["frame"]["source_sha256"] == hashlib.sha256(original).hexdigest()
    assert data["calibrations"] == json.loads(scale.read_bytes())["viewports"]
    assert route(plans, scale, [*vertices, vertices[0]], evidence=False) == 0
    assert capsys.readouterr().out.strip() == "12 ft"
    assert plans.read_bytes() == original


def test_path_checks_each_leg_for_conflicting_scale(plans, tmp_path, capsys):
    first, both = tmp_path / "plan.json", tmp_path / "inset.json"
    assert calibrate(plans, first, distance=6, unit="ft") == 0
    assert (
        calibrate(
            plans, both, (50, 68, 60, 72), (51, 70, 59, 70), 80, "ft", ("--extend", str(first))
        )
        == 0
    )
    capsys.readouterr()
    assert route(plans, both, [(40, 40), (40, 70), (80, 70)]) == 2
    failure = capsys.readouterr()
    assert failure.out == "" and "conflicting scales" in failure.err
    assert route(plans, both, [(40, 40), (80, 40), (80, 70)], evidence=False) == 0
    assert capsys.readouterr().out.strip() == "7 ft"


@pytest.mark.parametrize(
    ("vertices", "message"),
    [
        ([(10, 10)], "at least one more point"),
        ([(10, 10), (30, 30), (30, 30)], "consecutive"),
        ([(10, 10), (200, 100), (10, 20)], "covers the whole"),
        ([(10, 10), (float("nan"), 30)], "inside the displayed crop"),
    ],
)
def test_invalid_route_returns_no_quantity(plans, tmp_path, capsys, vertices, message):
    scale = tmp_path / "reference.json"
    assert calibrate(plans, scale) == 0
    capsys.readouterr()
    assert route(plans, scale, vertices) == 2
    failed = capsys.readouterr()
    assert failed.out == "" and message in failed.err


def test_connected_path_picker_shows_ordered_legs_and_undo(monkeypatch):
    from matplotlib.backend_bases import KeyEvent, MouseButton, MouseEvent
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from cad_dxf_agent.cli.pdf_measure import _pick_open_path

    fig = Figure()
    canvas = FigureCanvasAgg(fig)
    ax = fig.subplots()
    ax.set(xlim=(0, 100), ylim=(100, 0))
    canvas.draw()
    monkeypatch.setattr(fig, "show", lambda: None)
    done = []
    monkeypatch.setattr(canvas, "stop_event_loop", lambda: done.append(True))

    def events(_timeout):
        def click(x, y, button=MouseButton.LEFT):
            px, py = ax.transData.transform((x, y))
            event = MouseEvent("button_press_event", canvas, px, py, button=button)
            canvas.callbacks.process(event.name, event)

        click(10, 10)
        canvas.widgetlock(ax)
        click(90, 90)
        canvas.widgetlock.release(ax)
        click(20, 15)
        click(20, 15, MouseButton.RIGHT)
        click(10, 40)
        click(50, 40)
        xs, ys = ax.lines[-1].get_data()
        assert xs == pytest.approx([10, 10, 50]) and ys == pytest.approx([10, 40, 40])
        canvas.callbacks.process(
            "key_press_event", KeyEvent("key_press_event", canvas, key="enter")
        )

    monkeypatch.setattr(canvas, "start_event_loop", events)
    picked = _pick_open_path(fig, ax)
    assert done == [True]
    assert [x for x, _ in picked] == pytest.approx([10, 10, 50])
    assert [y for _, y in picked] == pytest.approx([10, 40, 40])


def review_pdf(report, source, scales, output=None):
    args = [
        "review-pdf-measurement",
        str(report),
        "--source",
        str(source),
        "--calibration",
        str(scales),
    ]
    if output is not None:
        args.extend(["--pdf", str(output)])
    return main(args)


@pytest.mark.parametrize("kind", ["straight", "route", "area", "legacy"])
def test_review_recomputes_saved_measurement(plans, tmp_path, capsys, kind):
    scales, report = tmp_path / "scale.json", tmp_path / "report.json"
    assert calibrate(plans, scales) == 0
    capsys.readouterr()
    if kind == "straight":
        assert measure(plans, scales) == 0
    elif kind == "route":
        assert route(plans, scales, [(10, 20), (30, 50), (80, 50)]) == 0
    else:
        assert (
            trace(
                plans,
                scales,
                [(10, 10), (90, 10), (90, 90), (10, 90)],
                openings=[(20, 20, 40, 20, 40, 40)] if kind == "area" else [],
            )
            == 0
        )
    data = json.loads(capsys.readouterr().out)
    if kind == "legacy":
        for field in ("openings", "gross_area", "deducted_area"):
            del data[field]
    report.write_text(json.dumps(data))
    assert review_pdf(report, plans, scales) == 0
    assert "Verified" in capsys.readouterr().out
    if kind == "route":
        data["segment_lengths"].reverse()
    elif kind == "area":
        data["openings"][0]["physical_area"] *= 2
    elif kind == "legacy":
        data["physical_area"] *= 2
    else:
        data["physical_length"] *= 2
    report.write_text(json.dumps(data))
    out = tmp_path / "invalid.pdf"
    assert review_pdf(report, plans, scales, out) == 2
    assert "differs" in capsys.readouterr().err
    assert not out.exists()


def test_review_requires_independent_calibration_and_exact_source(plans, tmp_path, capsys):
    scales, report, inset = (tmp_path / f"{name}.json" for name in ("scale", "report", "inset"))
    assert calibrate(plans, scales) == 0
    assert (
        calibrate(
            plans, inset, (45, 40, 65, 80), (45, 50, 55, 50), 40, "mm", ("--extend", str(scales))
        )
        == 0
    )
    capsys.readouterr()
    assert measure(plans, scales) == 0
    report.write_text(capsys.readouterr().out)
    assert review_pdf(report, plans, inset) == 2
    assert "conflicting" in capsys.readouterr().err
    original = report.read_text()
    report.write_text(original.replace('"unit":', '"unit":"ft","unit":', 1))
    assert review_pdf(report, plans, scales) == 2
    assert "duplicate field" in capsys.readouterr().err
    data = json.loads(original)
    data["vertices"] = data["line"]
    report.write_text(json.dumps(data))
    assert review_pdf(report, plans, scales) == 2
    assert "Extra inputs" in capsys.readouterr().err
    del data["vertices"]
    data["calibrations"] = []
    report.write_text(json.dumps(data))
    assert review_pdf(report, plans, scales) == 2
    assert "calibrations differs" in capsys.readouterr().err
    report.write_text(original)
    plans.write_bytes(plans.read_bytes() + b"\n")
    assert review_pdf(report, plans, scales) == 2
    assert "source revision" in capsys.readouterr().err


def test_review_pdf_never_overwrites_sources_or_racing_destination(
    plans, tmp_path, capsys, monkeypatch
):
    from cad_dxf_agent.core import pdf_measure_highlights as highlights

    scales, report = tmp_path / "scale.json", tmp_path / "report.json"
    assert calibrate(plans, scales) == 0
    capsys.readouterr()
    assert measure(plans, scales) == 0
    report.write_text(capsys.readouterr().out)
    original = plans.read_bytes()
    assert review_pdf(report, plans, scales, plans) == 2
    assert "already exists" in capsys.readouterr().err
    assert plans.read_bytes() == original
    out = tmp_path / "racing.pdf"

    def racing_draw(pdf, *args):
        from matplotlib.figure import Figure

        pdf.savefig(Figure())
        out.write_bytes(b"existing review")

    monkeypatch.setattr(highlights, "_draw_page", racing_draw)
    assert review_pdf(report, plans, scales, out) == 2
    assert out.read_bytes() == b"existing review"
    error = capsys.readouterr()
    assert not error.out
    assert "exists" in error.err.lower()


def test_review_marks_rotated_crop_on_sheet_and_detail(tmp_path, capsys):
    import numpy as np

    pdf = FPDF(unit="pt", format=(200, 300), orientation="L")
    pdf.add_page()
    pdf.set_draw_color(0, 175, 0)
    pdf.set_line_width(8)
    pdf.line(10, 70, 100, 70)
    original, source = tmp_path / "plan.pdf", tmp_path / "rotated.pdf"
    pdf.output(original)
    with pdfium.PdfDocument(original) as doc:
        p = doc[0]
        p.set_cropbox(5, 95, 145, 195)
        p.set_rotation(90)
        p.close()
        doc.save(source)
    scales, report, out = tmp_path / "scale.json", tmp_path / "report.json", tmp_path / "output.pdf"
    assert calibrate(source, scales, (0, 0, 100, 140), (75, 5, 75, 65)) == 0
    capsys.readouterr()
    assert measure(source, scales, (35, 5, 35, 95)) == 0
    report.write_text(capsys.readouterr().out)
    assert review_pdf(report, source, scales, out) == 0
    with pdfium.PdfDocument(out) as doc:
        assert len(doc) == 2
        green_widths = []
        for number in range(2):
            page = doc[number]
            bitmap = page.render(scale=2)
            pixels = np.asarray(bitmap.to_pil().convert("RGB"))
            r, g, b = pixels.transpose(2, 0, 1)
            green = (g > 110) & (r < 50) & (b < 50)
            red = (r > 145) & (g < 80) & (b < 105)
            rows = np.where(green.any(axis=1))[0]
            mid = rows[len(rows) // 2]
            band, mark = np.where(green[mid])[0], np.where(red[mid])[0]
            assert band.min() < mark.min() <= mark.max() < band.max()
            assert abs(band.mean() - mark.mean()) < 2
            green_widths.append(band.max() - band.min())
            bitmap.close()
            page.close()
        assert green_widths[1] > green_widths[0]


def test_measurement_output_matches_stdout_and_preserves_inputs(plans, tmp_path, capsys):
    scale = tmp_path / "scale.json"
    assert calibrate(plans, scale) == 0
    capsys.readouterr()
    args = [
        "measure-pdf",
        str(plans),
        "--unit",
        "in",
        "--calibration",
        str(scale),
        "--line",
        "10",
        "70",
        "100",
        "70",
        "--json",
        "--output",
    ]
    dest = tmp_path / "測定.json"
    assert main([*args, str(dest)]) == 0
    report = json.loads(dest.read_text(encoding="utf-8"))
    assert json.loads(capsys.readouterr().out) == report
    assert report["physical_length"] == 3
    for occupied in (scale, plans, dest):
        original = occupied.read_bytes()
        assert main([*args, str(occupied)]) == 2
        error = capsys.readouterr()
        assert not error.out and error.err
        assert occupied.read_bytes() == original


def test_measurement_picker_cancel_keeps_output_absent(plans, tmp_path, capsys, monkeypatch):
    scale, dest = tmp_path / "scale.json", tmp_path / "route.json"
    assert calibrate(plans, scale) == 0
    capsys.readouterr()

    def cancel(*args, **kwargs):
        raise ValueError("point selection cancelled")

    monkeypatch.setattr("cad_dxf_agent.cli.pdf_measure.pick_pdf_points", cancel)
    assert (
        main(
            [
                "measure-path-pdf",
                str(plans),
                "--unit",
                "in",
                "--calibration",
                str(scale),
                "--output",
                str(dest),
            ]
        )
        == 2
    )
    error = capsys.readouterr()
    assert not error.out and "cancelled" in error.err
    assert not dest.exists()


@pytest.mark.parametrize(
    ("vertices", "context_point"),
    [
        ([(10, 120), (10, 280)], (250, 200)),
        ([(60, 350), (260, 350)], (150, 215)),
    ],
)
def test_trace_detail_fills_available_paper_near_sheet_edges(vertices, context_point):
    from cad_dxf_agent.core.pdf_measure_highlights import _detail_bounds
    from cad_dxf_agent.models.pdf_page import PageFrame

    frame = PageFrame(source_sha256="0" * 64, page=1, width=440, height=360)
    left, top, right, bottom = _detail_bounds(vertices, frame)
    assert 0 <= left < right <= frame.width
    assert 0 <= top < bottom <= frame.height
    for x, y in [*vertices, context_point]:
        assert left <= x <= right and top <= y <= bottom
    assert (right - left) / (bottom - top) == pytest.approx((11 * 0.9) / (8.5 * 0.73))
    if vertices[0][0] == vertices[1][0]:
        assert bottom - top == pytest.approx(160 * 1.24)
    else:
        assert right - left == pytest.approx(200 * 1.24)


@pytest.mark.parametrize("kind", ["length", "path_length", "net_area"])
def test_coordination_pdf_replays_crop_calibration_and_trace(plans, tmp_path, capsys, kind):
    source = tmp_path / "rotated sheet.pdf"
    with pdfium.PdfDocument(plans) as doc:
        page = doc[0]
        page.set_cropbox(5, 95, 145, 195)
        page.set_rotation(90)
        page.close()
        doc.save(source)
    scale, saved, evidence = (tmp_path / f"{n}.json" for n in ("scale", "trace", "evidence"))
    assert calibrate(source, scale, (0, 0, 100, 140), (75, 5, 75, 65)) == 0
    capsys.readouterr()
    if kind == "length":
        assert measure(source, scale, (35, 5, 35, 95)) == 0
        expected = 3.0
    elif kind == "path_length":
        assert route(source, scale, [(35, 5), (75, 5), (75, 95)], unit="in") == 0
        expected = 13 / 3
    else:
        assert trace(source, scale, [(35, 5), (75, 5), (75, 95), (35, 95)], unit="in") == 0
        expected = 4.0
    saved.write_text(capsys.readouterr().out, encoding="utf-8")
    args = [
        "review-pdf-measurement",
        str(saved),
        "--source",
        str(source),
        "--calibration",
        str(scale),
    ]
    export = [*args, "--export-evidence", str(evidence)]
    check = [*args, "--check-evidence", str(evidence)]
    assert main(export) == 0
    original = evidence.read_bytes()
    assert main(export) == 2
    assert evidence.read_bytes() == original
    assert main(check) == 0
    result = json.loads(original)
    assert result["operation"] == "pdf." + kind
    assert result["value"] == pytest.approx(expected)
    assert result["unit"] == ("in2" if kind == "net_area" else "in")
    assert result["sources"] == [
        {
            "kind": "pdf",
            "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "page": 1,
            "rotation": 90,
            "crop": [5, 95, 145, 195],
            "calibration_sha256": hashlib.sha256(scale.read_bytes()).hexdigest(),
        }
    ]
    placement = result["evidence"][0]["transform"]
    assert placement["matrix"] == [[0, 1, 0, -95], [1, 0, 0, -5], [0, 0, 1, 0]]
    assert placement["unit_scale"] == pytest.approx(1 / 30)
    assert result["artifacts"][0]["sha256"] == hashlib.sha256(saved.read_bytes()).hexdigest()
    assert str(tmp_path) not in original.decode()
    for key, value in (("unit", "mm"), ("value", 42), ("schema_version", 2)):
        evidence.write_text(json.dumps({**result, key: value}))
        assert main(check) == 2
    result["sources"][0]["rotation"] = 180
    evidence.write_text(json.dumps(result))
    assert main(check) == 2
    evidence.write_bytes(b'{"value": 1,' + original[1:])
    assert main(check) == 2
    assert "duplicate field" in capsys.readouterr().err
    evidence.write_bytes(original)
    # Formatting-only changes still invalidate the exact input snapshots.
    for input_path in (scale, saved):
        old = input_path.read_bytes()
        input_path.write_bytes(old + b"\n")
        assert main(check) == 2
        assert "differs" in capsys.readouterr().err
        input_path.write_bytes(old)
    assert main(check) == 0
    saved.write_text(json.dumps({**json.loads(saved.read_bytes()), "frame": {}}))
    denied = tmp_path / "denied.json"
    assert main([*args, "--export-evidence", str(denied)]) == 2
    assert not denied.exists()
