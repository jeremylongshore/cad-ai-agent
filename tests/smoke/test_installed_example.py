"""Run the analyst's first review through the installed console script."""

import csv
import hashlib
import io
import json
import os
import subprocess
import sysconfig
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile


class InstalledExampleTest(unittest.TestCase):
    def test_export_pdf_sheet_without_overwriting(self):
        executable = "cad-analyze.exe" if os.name == "nt" else "cad-analyze"
        cli = Path(sysconfig.get_path("scripts")) / executable
        with tempfile.TemporaryDirectory() as directory:
            sheet = Path(directory) / "slab example.pdf"
            command = [str(cli), "example", "--pdf-sheet", sheet.name]
            subprocess.run(command, cwd=directory, capture_output=True, check=True)
            self.assertTrue(sheet.read_bytes().startswith(b"%PDF-"))
            sheet.write_bytes(b"existing drawing")
            self.assertEqual(
                subprocess.run(command, cwd=directory, capture_output=True).returncode, 2
            )
            self.assertEqual(sheet.read_bytes(), b"existing drawing")

    def test_first_office_review(self):
        executable = "cad-analyze.exe" if os.name == "nt" else "cad-analyze"
        cli = Path(sysconfig.get_path("scripts")) / executable
        with tempfile.TemporaryDirectory() as directory:
            cwd = Path(directory)

            def run(*args, check=True):
                return subprocess.run(
                    [str(cli), *args], cwd=cwd, capture_output=True, text=True, check=check
                )

            self.assertIn("PARTITIONS: +20.00 ft", run("example").stdout)
            self.assertEqual(list(cwd.iterdir()), [])
            bundle = cwd / "office sample.zip"
            self.assertIn("OUTLET: +1.00 ea", run("example", "--output", bundle.name).stdout)
            original = bundle.read_bytes()
            repeat = cwd / "repeated.zip"
            run("example", "--output", repeat.name)
            self.assertEqual(repeat.read_bytes(), original)
            self.assertEqual(run("example", "--output", bundle.name, check=False).returncode, 2)
            self.assertEqual(bundle.read_bytes(), original)
            with ZipFile(bundle) as zipped:
                self.assertEqual(zipped.namelist(), sorted(zipped.namelist()))
                self.assertTrue(
                    all(entry.date_time == (1980, 1, 1, 0, 0, 0) for entry in zipped.infolist())
                )
                self.assertEqual(
                    set(zipped.namelist()),
                    {"issued.dxf", "addendum.dxf", "schedule.json", "README.md", "LICENSE"},
                )
                self.assertIn(b"Apache License", zipped.read("LICENSE"))
                zipped.extractall(cwd)

            schedule = json.loads((cwd / "schedule.json").read_bytes())
            actual = json.loads(
                run(
                    "compare-takeoff", "issued.dxf", "addendum.dxf", "--unit", "ft", "--json"
                ).stdout
            )
            self.assertEqual(schedule, actual)
            compared = ["compare-takeoff", "issued.dxf", "addendum.dxf", "--unit", "ft"]
            legacy = subprocess.run(
                [str(cli), *compared],
                cwd=cwd,
                capture_output=True,
                check=True,
                env={**os.environ, "PYTHONIOENCODING": "cp1252"},
            )
            self.assertIn("0.00 -> 20.00 (+20.00 ft)", legacy.stdout.decode("cp1252"))
            run(*compared, "--output", "measured.json")
            self.assertEqual(json.loads((cwd / "measured.json").read_bytes()), schedule)
            for side, name in [("before", "issued.dxf"), ("after", "addendum.dxf")]:
                digest = hashlib.sha256((cwd / name).read_bytes()).hexdigest()
                self.assertEqual(schedule[side]["sha256"], digest)
            rows = {
                row["scope"]: (row["before"], row["after"], row["delta"], row["unit"])
                for row in schedule["rows"]
            }
            self.assertEqual(
                rows,
                {
                    "Enclosed area at elevation 0 ft": (600, 600, 0, "sq_ft"),
                    "EXTERIOR": (100, 100, 0, "ft"),
                    "PARTITIONS": (0, 20, 20, "ft"),
                    "OUTLET": (2, 3, 1, "ea"),
                },
            )
            run(
                "review-takeoff",
                "schedule.json",
                "--row",
                "9581978c280f",
                "--accept",
                "--reviewer",
                "Example reviewer",
                "--save",
                "reviewed.json",
            )
            verified = run(
                "review-takeoff",
                "reviewed.json",
                "--verify",
                "--before",
                "issued.dxf",
                "--after",
                "addendum.dxf",
                "--csv-file",
                "verified quantities.csv",
            )
            self.assertIn("all 4 measured rows", verified.stderr)
            exported = (cwd / "verified quantities.csv").read_text(encoding="utf-8")
            self.assertEqual(exported, run("review-takeoff", "reviewed.json", "--csv").stdout)
            records = csv.DictReader(io.StringIO(exported))
            partition = next(r for r in records if r["Scope"] == "PARTITIONS")
            self.assertEqual(partition["Review status"], "accepted")
            self.assertEqual(float(partition["Reviewed delta"]), 20)

            self._check_plugin_commands(cwd, cli, schedule)

    def _check_plugin_commands(self, cwd, cli, schedule):
        # The skill reads these JSON fields to explain the office addendum.
        cases = [
            ("compliance", ["--profile", "ada"], {"profile_name": "ada", "entity_count": 8}),
            ("health", [], {"entity_count": 8}),
            ("takeoff", ["--unit", "ft"], {"entity_count": 8, "zone_count": 2}),
            ("summary", [], {"total_area": 600, "room_count": 2}),
            ("rfi", [], {"entity_count": 8, "zone_count": 2}),
            ("zones", [], {"total_area": 600, "zone_count": 2}),
        ]
        for command, options, fields in cases:
            with self.subTest(command=command):
                result = subprocess.run(
                    [cli, command, "addendum.dxf", *options, "--json"],
                    cwd=cwd,
                    capture_output=True,
                    check=True,
                )
                data = json.loads(result.stdout)
                for key, expected in fields.items():
                    self.assertEqual(data[key], expected)
        revision = cli.with_name("cad-revision" + cli.suffix)
        for after, changes in [("issued.dxf", 0), ("addendum.dxf", 2)]:
            result = subprocess.run(
                [revision, "--json", "diff", "issued.dxf", after], cwd=cwd, capture_output=True
            )
            self.assertEqual(result.returncode, int(changes > 0), result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual(data["total_changes"], changes)
            self.assertEqual(data["summary"]["added"], changes)
        result = subprocess.run(
            [cli, "review-takeoff", "reviewed.json", "--json"],
            cwd=cwd,
            capture_output=True,
            check=True,
        )
        review = json.loads(result.stdout)
        self.assertEqual(review["schedule"], schedule)
        self.assertEqual(review["actions"][-1]["decision"], "accepted")
        for side, name in [("before", "issued.dxf"), ("after", "addendum.dxf")]:
            self.assertEqual(
                hashlib.sha256((cwd / name).read_bytes()).hexdigest(), schedule[side]["sha256"]
            )


if __name__ == "__main__":
    unittest.main()
