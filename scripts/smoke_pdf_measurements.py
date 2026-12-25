"""Save and reopen measurements of the bundled slab using the installed console script."""

import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
import sysconfig
from importlib.metadata import version
from pathlib import Path

import pdfplumber


def rehearse(directory: Path) -> None:
    directory.mkdir()  # Keep earlier runs intact.
    cli = Path(sysconfig.get_path("scripts")) / (
        "cad-analyze.exe" if os.name == "nt" else "cad-analyze"
    )

    def run(*args: str, expected: int = 0) -> str:
        result = subprocess.run(
            [cli, *args],
            cwd=directory,
            capture_output=True,
            env={**os.environ, "PYTHONIOENCODING": "cp1252"},
            timeout=90,
        )
        stdout, stderr = (stream.decode("cp1252") for stream in (result.stdout, result.stderr))
        receipt = dict(args=args, exit_code=result.returncode, stdout=stdout, stderr=stderr)
        with (directory / "commands.jsonl").open("a", encoding="utf-8") as log:
            print(json.dumps(receipt), file=log)
        assert result.returncode == expected, receipt
        if expected:
            assert not stdout and stderr, receipt
        return stdout.strip()

    print(f"Testing {cli} ({version('cad-dxf-agent')}) with {sys.version}")
    sheet, scale = "slab.pdf", "scale.json"
    run("example", "--pdf-sheet", sheet)
    run(
        "calibrate-pdf",
        sheet,
        "--viewport",
        "50",
        "80",
        "520",
        "440",
        "--reference",
        "100",
        "94",
        "500",
        "94",
        "--unit",
        "ft",
        "--distance",
        "40",
        "--output",
        scale,
    )
    source_digest = hashlib.sha256((directory / sheet).read_bytes()).hexdigest()
    calibration = (directory / scale).read_bytes()
    options = (sheet, "--calibration", scale, "--unit", "ft")
    start = ("--vertex", "100", "120", "--vertex", "500", "120", "--vertex", "500", "420")
    stair = ("170", "180", "230", "180", "230", "280", "170", "280")
    shaft = ("385", "295", "425", "295", "425", "345", "385", "345")
    cases = [
        ("measure-pdf", ("--line", "100", "120", "500", "120"), "40 ft"),
        ("measure-path-pdf", start, "70 ft"),
        (
            "measure-area-pdf",
            (*start, "--vertex", "100", "420", "--opening", *stair, "--opening", *shaft),
            "1120 ft2 net (1200 ft2 gross, 80 ft2 deducted)",
        ),
    ]
    for command, geometry, summary in cases:
        name = f"{command} 測定.json"
        path = directory / name
        args = (command, *options, *geometry, "--output", name)
        assert run(*args) == summary
        saved = path.read_bytes()
        data = json.loads(saved.decode("utf-8"))
        assert data["frame"]["source_sha256"] == source_digest
        assert data["calibrations"] == json.loads(calibration)["viewports"]
        assert json.loads(run(command, *options, *geometry, "--json")) == data
        review = ("review-pdf-measurement", name, "--source", sheet, "--calibration", scale)
        if command == "measure-area-pdf":
            assert [opening["physical_area"] for opening in data["openings"]] == [60, 20]
            evidence = "slab-evidence 測定.json"
            run(*review, "--export-evidence", evidence)
            result = json.loads((directory / evidence).read_bytes())
            assert (result["operation"], result["value"], result["unit"]) == (
                "pdf.net_area",
                1120,
                "ft2",
            )
            source = result["sources"][0]
            assert source["source_sha256"] == source_digest
            assert source["calibration_sha256"] == hashlib.sha256(calibration).hexdigest()
            assert result["artifacts"][0]["sha256"] == hashlib.sha256(saved).hexdigest()
            run(*review, "--check-evidence", evidence)
            altered = "altered-evidence.json"
            (directory / altered).write_text(
                json.dumps({**result, "value": 1200}), encoding="utf-8"
            )
            run(*review, "--check-evidence", altered, expected=2)
            run(*review, "--pdf", "slab-review.pdf")
            with pdfplumber.open(directory / "slab-review.pdf") as pdf:
                assert len(pdf.pages) == 2
                for page in pdf.pages:
                    text = page.extract_text()
                    assert source_digest in text and "1120 ft2 net" in text
        else:
            assert "Verified " + summary in run(*review)
        run(*args, expected=2)
        assert path.read_bytes() == saved

    # The second issue moves the plan to page two at half the previous plot scale.
    revised, revised_scale = "addendum.pdf", "addendum-scale.json"
    run("example", "--pdf-addendum", revised)
    run(
        "calibrate-pdf",
        revised,
        "--page",
        "2",
        "--viewport",
        "80",
        "80",
        "320",
        "300",
        "--reference",
        "100",
        "94",
        "300",
        "94",
        "--distance",
        "12192",
        "--unit",
        "mm",
        "--output",
        revised_scale,
    )
    run(
        "measure-area-pdf",
        revised,
        "--page",
        "2",
        "--calibration",
        revised_scale,
        "--unit",
        "m",
        "--vertex",
        "100",
        "120",
        "--vertex",
        "300",
        "120",
        "--vertex",
        "300",
        "280",
        "--vertex",
        "100",
        "280",
        "--opening",
        "125",
        "140",
        "165",
        "140",
        "165",
        "190",
        "125",
        "190",
        "--opening",
        "240",
        "220",
        "260",
        "220",
        "260",
        "245",
        "240",
        "245",
        "--output",
        "revised-area.json",
    )
    sources = (
        "--before-source",
        sheet,
        "--before-calibration",
        scale,
        "--after-source",
        revised,
        "--after-calibration",
        revised_scale,
    )
    compare = (
        "compare-pdf-measurements",
        "measure-area-pdf 測定.json",
        "revised-area.json",
        "--scope",
        "Level 01 slab",
        "--unit",
        "ft",
        *sources,
    )
    assert run(*compare, "--output", "change.json") == "1120.00 -> 1180.00 ft2 (change +60.00 ft2)"
    change = json.loads((directory / "change.json").read_bytes())
    assert change["after"]["unit"] == "m2" and change["before"]["unit"] == "ft2"
    assert [len(change[side]["openings"]) for side in ("before", "after")] == [2, 2]
    assert [change[side]["frame"]["page"] for side in ("before", "after")] == [1, 2]
    review_change = ("review-pdf-change", "change.json", *sources)
    assert run(*review_change, "--output", "change.csv").startswith(
        "Verified 1120.00 -> 1180.00 ft2"
    )
    with (directory / "change.csv").open(encoding="utf8", newline="") as stream:
        [row] = list(csv.DictReader(stream))
    assert [row[key] for key in ("Scope", "Delta", "Before page", "After page")] == [
        "Level 01 slab",
        "60.00",
        "1",
        "2",
    ]
    for role, filename in (("Before", sheet), ("After", revised)):
        assert (
            row[f"{role} SHA-256"]
            == hashlib.sha256((directory / filename).read_bytes()).hexdigest()
        )
    run(*compare, "--output", "change.json", expected=2)
    wrong = (*sources[:-1], scale)
    run("review-pdf-change", "change.json", *wrong, "--output", "unverified.csv", expected=2)
    assert not (directory / "unverified.csv").exists()

    run(
        "measure-pdf",
        *options,
        "--line",
        "1",
        "1",
        "1",
        "1",
        "--output",
        "invalid.json",
        expected=2,
    )
    assert not (directory / "invalid.json").exists()
    assert hashlib.sha256((directory / sheet).read_bytes()).hexdigest() == source_digest
    assert (directory / scale).read_bytes() == calibration


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="New directory for the drawings and run log")
    rehearse(parser.parse_args().directory)
