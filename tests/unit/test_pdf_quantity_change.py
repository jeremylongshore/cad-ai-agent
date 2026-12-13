import csv
import json
from pathlib import Path

import pytest

from cad_dxf_agent.cli.analyze import main

SLAB = Path(__file__).parents[2] / "src/cad_dxf_agent/examples/slab"


@pytest.fixture
def traces(tmp_path):
    sources = []
    reports = []
    for name, pdf, page, ref in (("before", "slab.pdf", 1, 500), ("after", "addendum.pdf", 2, 300)):
        source = SLAB / pdf
        cal = tmp_path / f"{name}-scale.json"
        report = tmp_path / f"{name}.json"
        assert (
            main(
                [
                    "calibrate-pdf",
                    str(source),
                    "--page",
                    str(page),
                    "--viewport",
                    "80",
                    "80",
                    str(ref + 10),
                    "300",
                    "--reference",
                    "100",
                    "94",
                    str(ref),
                    "94",
                    "--distance",
                    "40",
                    "--unit",
                    "ft",
                    "--output",
                    str(cal),
                ]
            )
            == 0
        )
        common = [str(source), "--page", str(page), "--calibration", str(cal)]
        if name == "before":
            args = ["measure-pdf", *common, "--line", "100", "120", "500", "120", "--unit", "in"]
        else:
            args = [
                "measure-path-pdf",
                *common,
                "--vertex",
                "100",
                "120",
                "--vertex",
                "300",
                "120",
                "--vertex",
                "300",
                "145",
                "--unit",
                "m",
            ]
        assert main([*args, "--output", str(report)]) == 0
        sources.extend([f"--{name}-source", str(source), f"--{name}-calibration", str(cal)])
        reports.append(str(report))
    return reports, sources


def test_linear_and_routed_change_replays_and_exports(traces, tmp_path, capsys):
    reports, sources = traces
    path = tmp_path / "signed.json"
    cmd = ["compare-pdf-measurements", *reports, *sources, "--scope", "=duct", "--unit", "ft"]
    assert main([*cmd, "--output", str(path)]) == 0
    saved = json.loads(path.read_bytes())
    assert [saved[k] for k in ("unit", "before_quantity", "after_quantity", "delta")] == [
        "ft",
        "40.00",
        "45.00",
        "5.00",
    ]
    assert saved["before"]["unit"] == "in" and saved["after"]["unit"] == "m"
    assert len(saved["after"]["segment_lengths"]) == 2
    csv_path = tmp_path / "sheet.csv"
    replay = ["review-pdf-change", str(path), *sources]
    assert main([*replay, "--output", str(csv_path)]) == 0
    with csv_path.open(newline="") as f:
        [row] = csv.DictReader(f)
    assert [row[k] for k in ("Scope", "Delta", "Before page", "After page")] == [
        "'=duct",
        "5.00",
        "1",
        "2",
    ]
    original = csv_path.read_bytes()
    assert main([*replay, "--output", str(csv_path)]) == 2
    assert csv_path.read_bytes() == original
    # Swapping the two sources reverses the change. A same-source comparison is an explicit control.
    for left, right, expected in ((1, 0, "-1.524"), (0, 0, "0.000")):
        opts = [
            "--before-source",
            sources[left * 4 + 1],
            "--before-calibration",
            sources[left * 4 + 3],
            "--after-source",
            sources[right * 4 + 1],
            "--after-calibration",
            sources[right * 4 + 3],
        ]
        capsys.readouterr()
        assert (
            main(
                [
                    "compare-pdf-measurements",
                    reports[left],
                    reports[right],
                    *opts,
                    "--scope",
                    "duct",
                    "--unit",
                    "m",
                    "--decimals",
                    "3",
                    "--json",
                ]
            )
            == 0
        )
        assert json.loads(capsys.readouterr().out)["delta"] == expected


@pytest.mark.parametrize(
    "damage", ["amount", "trace", "calibration", "source", "kind", "dimension", "duplicate"]
)
def test_invalid_handoff_cannot_publish(traces, tmp_path, damage, capsys):
    reports, sources = traces
    path = tmp_path / "signed.json"
    assert (
        main(
            [
                "compare-pdf-measurements",
                *reports,
                *sources,
                "--scope",
                "duct",
                "--unit",
                "ft",
                "--output",
                str(path),
            ]
        )
        == 0
    )
    change = json.loads(path.read_bytes())
    if damage == "amount":
        change["delta"] = "123"
    elif damage == "trace":
        change["before"]["physical_length"] = 200
    elif damage == "source":
        sources[5] = sources[1]
    elif damage == "calibration":
        sources[7] = sources[3]
    elif damage == "kind":
        change["unit"] = "ft2"
    elif damage == "dimension":
        area = tmp_path / "area.json"
        assert (
            main(
                [
                    "measure-area-pdf",
                    sources[1],
                    "--calibration",
                    sources[3],
                    "--unit",
                    "ft",
                    "--vertex",
                    "100",
                    "120",
                    "--vertex",
                    "500",
                    "120",
                    "--vertex",
                    "500",
                    "200",
                    "--output",
                    str(area),
                ]
            )
            == 0
        )
        change["before"] = json.loads(area.read_bytes())
    raw = json.dumps(change)
    if damage == "duplicate":
        raw = raw.replace('"delta":', '"delta": "0.00", "delta":')
    path.write_text(raw)
    capsys.readouterr()
    out = tmp_path / "unverified.csv"
    assert main(["review-pdf-change", str(path), *sources, "--output", str(out)]) == 2
    result = capsys.readouterr()
    assert not result.out and result.err and not out.exists()


def test_round_each_quantity_before_subtracting(traces, tmp_path, capsys):
    reports, sources = traces
    # Independent values of 40.004 and 40.006 ft give displayed quantities 40.00 and 40.01.
    for report, endpoint in zip(reports, ("500.04", "500.06"), strict=True):
        dest = tmp_path / ("rounded-" + Path(report).name)
        assert (
            main(
                [
                    "measure-pdf",
                    sources[1],
                    "--calibration",
                    sources[3],
                    "--unit",
                    "ft",
                    "--line",
                    "100",
                    "120",
                    endpoint,
                    "120",
                    "--output",
                    str(dest),
                ]
            )
            == 0
        )
    capsys.readouterr()
    assert (
        main(
            [
                "compare-pdf-measurements",
                str(tmp_path / "rounded-before.json"),
                str(tmp_path / "rounded-after.json"),
                "--before-source",
                sources[1],
                "--after-source",
                sources[1],
                "--before-calibration",
                sources[3],
                "--after-calibration",
                sources[3],
                "--scope",
                "alignment",
                "--unit",
                "ft",
                "--json",
            ]
        )
        == 0
    )
    row = json.loads(capsys.readouterr().out)
    assert [row[k] for k in ("before_quantity", "after_quantity", "delta")] == [
        "40.00",
        "40.01",
        "0.01",
    ]
