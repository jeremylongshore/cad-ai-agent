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
            self.assertEqual(run("example", "--output", bundle.name, check=False).returncode, 2)
            self.assertEqual(bundle.read_bytes(), original)
            with ZipFile(bundle) as zipped:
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
                    "Detected room area": (600, 600, 0, "sq_ft"),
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
            records = csv.DictReader(
                io.StringIO(run("review-takeoff", "reviewed.json", "--csv").stdout)
            )
            partition = next(r for r in records if r["Scope"] == "PARTITIONS")
            self.assertEqual(partition["Review status"], "accepted")
            self.assertEqual(float(partition["Reviewed delta"]), 20)


if __name__ == "__main__":
    unittest.main()
