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


def test_packet_with_same_named_originals_replays_in_empty_folder(traces, tmp_path, monkeypatch):
    import hashlib
    from zipfile import ZipFile

    import pdfplumber

    reports, sources = traces
    packet = tmp_path / "handoff.zip"
    for index in (1, 5):
        destination = tmp_path / str(index) / "Floor plan.pdf"
        destination.parent.mkdir()
        destination.write_bytes(Path(sources[index]).read_bytes())
        sources[index] = str(destination)
    args = ["compare-pdf-measurements", *reports, *sources, "--scope", "Duct", "--unit", "ft"]
    assert main([*args, "--output", str(packet)]) == 0
    original = packet.read_bytes()
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "946684800")
    repeat = tmp_path / "next export.zip"
    assert main([*args, "--output", str(repeat)]) == 0
    assert repeat.read_bytes() == original
    assert main([*args, "--output", str(packet)]) == 2
    assert original == packet.read_bytes()
    handoff = tmp_path / "recipient"
    with ZipFile(packet) as archive:
        assert archive.testzip() is None
        archive.extractall(handoff)
    replay = ["review-pdf-change", str(handoff / "change.json")]
    for side, page, index in (("before", 1, 1), ("after", 2, 5)):
        folder = handoff / side
        drawing = folder / "source" / "Floor plan.pdf"
        calibration = folder / "calibration.json"
        assert drawing.read_bytes() == Path(sources[index]).read_bytes()
        assert calibration.read_bytes() == Path(sources[index + 2]).read_bytes()
        digest = hashlib.sha256(drawing.read_bytes()).hexdigest()
        with pdfplumber.open(folder / "marked.pdf") as pdf:
            assert len(pdf.pages) == 2
            for sheet, title in zip(pdf.pages, ("Measurement review", "Trace detail"), strict=True):
                labels = sheet.extract_text()
                assert all(v in labels for v in (title, f"Page {page}", digest, drawing.name))
                assert sheet.images and sheet.curves
        replay.extend([f"--{side}-source", str(drawing), f"--{side}-calibration", str(calibration)])
    output = handoff / "replay.csv"
    assert main([*replay, "--output", str(output)]) == 0
    assert output.read_bytes() == (handoff / "change.csv").read_bytes()
    direct = tmp_path / "direct.csv"
    assert main(["review-pdf-change", str(packet), "--output", str(direct)]) == 0
    assert direct.read_bytes() == output.read_bytes()
    reissued = tmp_path / "verified handoff.zip"
    assert main(["review-pdf-change", str(packet), "--output", str(reissued)]) == 0
    assert reissued.read_bytes() == original == packet.read_bytes()
    assert main(["review-pdf-change", str(packet), "--output", str(direct)]) == 2
    assert direct.read_bytes() == output.read_bytes()


def test_packet_render_failure_never_publishes(traces, tmp_path, monkeypatch):
    from cad_dxf_agent.core import pdf_measure_highlights

    def fail(*args):
        raise OSError("could not write marked PDF")

    monkeypatch.setattr(pdf_measure_highlights, "export_review", fail)
    reports, sources = traces
    packet = tmp_path / "incomplete.zip"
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
                str(packet),
            ]
        )
        == 2
    )
    assert not packet.exists()


def test_pdf_change_packet_rejects_inconsistent_evidence_before_output(traces, tmp_path, capsys):
    from zipfile import ZipFile

    reports, sources = traces
    packet = tmp_path / "issued.zip"
    assert (
        main(
            [
                "compare-pdf-measurements",
                *reports,
                *sources,
                "--scope",
                "Duct",
                "--unit",
                "ft",
                "--output",
                str(packet),
            ]
        )
        == 0
    )
    with ZipFile(packet) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    changed = json.loads(members["change.json"])
    changed["delta"] = "50.00"
    cases = [
        ({"change.csv": members["change.csv"].replace(b"5.00,", b"50.00,")}, "change.csv differs"),
        ({"change.json": json.dumps(changed).encode()}, "change differs"),
        (
            {"after/source/addendum.pdf": members["after/source/addendum.pdf"] + b"\n"},
            "source revision",
        ),
        ({"after/calibration.json": members["before/calibration.json"]}, "after:"),
        ({"before/calibration.json": None}, "exactly one before/calibration.json"),
        ({"before/source/slab.pdf": None}, "one PDF filename"),
        ({"before/source/second.pdf": members["before/source/slab.pdf"]}, "one PDF filename"),
        (
            {"before/source/slab.pdf": None, "before/source/folder/plan.pdf": b""},
            "one PDF filename",
        ),
    ]
    delivered = tmp_path / "received.zip"
    output = tmp_path / "unverified.csv"
    for edits, reason in cases:
        with ZipFile(delivered, "w") as archive:
            for name, data in (members | edits).items():
                if data is not None:
                    archive.writestr(name, data)
        capsys.readouterr()
        assert main(["review-pdf-change", str(delivered), "--output", str(output)]) == 2
        result = capsys.readouterr()
        assert reason in result.err and not result.out and not output.exists()

    with ZipFile(packet, "a") as archive, pytest.warns(UserWarning, match="Duplicate"):
        archive.writestr("change.json", members["change.json"])
    assert main(["review-pdf-change", str(packet), "--json"]) == 2
    assert "exactly one change.json" in capsys.readouterr().err
    assert main(["review-pdf-change", str(packet), "--after-calibration", sources[7]]) == 2
    assert "omit external" in capsys.readouterr().err
    assert main(["review-pdf-change", str(tmp_path / "loose.json")]) == 2
    assert "--before-source" in capsys.readouterr().err
    delivered.write_bytes(b"not a ZIP")
    assert main(["review-pdf-change", str(delivered)]) == 2
    assert "Cannot read quantity packet" in capsys.readouterr().err


def test_pdf_manifest_covers_both_traces_and_calibrations(traces, tmp_path):
    from zipfile import ZipFile

    from cad_dxf_agent.cli.packet import publish_packet

    reports, sources = traces
    packet = tmp_path / "change.zip"
    args = ["compare-pdf-measurements", *reports, *sources, "--scope", "Duct", "--unit", "ft"]
    assert main([*args, "--output", str(packet), "--with-manifest"]) == 0
    with ZipFile(packet) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files["manifest.json"])
    assert manifest["kind"] == "pdf-change"
    assert len(manifest["artifacts"]) == 9
    marked = next(a for a in manifest["artifacts"] if a["member"] == "after/marked.pdf")
    assert marked["sources"] == ["after/source/addendum.pdf", "after/calibration.json"]
    replay = ["review-pdf-change", str(packet), "--require-manifest"]
    out = tmp_path / "verified.csv"
    assert main([*replay, "--output", str(out)]) == 0
    assert out.read_bytes() == files["change.csv"]
    assert main([*replay, "--with-manifest", "--output", str(tmp_path / "invalid.csv")]) == 2
    for name in ("after/marked.pdf", "before/calibration.json", "change.json", "change.csv"):
        bad = tmp_path / (Path(name).name + ".zip")
        publish_packet(bad, {**files, name: files[name] + b" "})
        assert main(["review-pdf-change", str(bad), "--output", str(tmp_path / "bad.csv")]) == 2
        assert not (tmp_path / "bad.csv").exists()
    del files["manifest.json"]
    stripped = tmp_path / "legacy.zip"
    publish_packet(stripped, files)
    assert main(["review-pdf-change", str(stripped), "--require-manifest"]) == 2
    assert main(["review-pdf-change", str(stripped)]) == 0
