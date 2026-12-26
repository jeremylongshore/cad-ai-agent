"""Check a wheel's fixed example with IfcClash in a separate test environment."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import ifcopenshell
import ifcopenshell.validate
from ifcclash.ifcclash import Clasher, ClashSettings


def verify(directory: Path) -> None:
    destination = directory / "example pair.zip"
    command = [
        sys.executable,
        "-I",
        "-m",
        "cad_dxf_agent.cli.analyze",
        "ifc-example",
        "--output",
        str(destination),
    ]
    result = subprocess.run(command, cwd=directory, check=True, stdout=subprocess.PIPE, timeout=120)
    report = json.loads(result.stdout)
    files = {"beam.ifc", "duct.ifc", "clear.ifc"}
    with ZipFile(destination) as archive:
        if sorted(archive.namelist()) != sorted([*files, "report.json"]):
            raise ValueError("Unexpected example inventory")
        if json.loads(archive.read("report.json")) != report:
            raise ValueError("Archived and printed reports differ")
        for name in files:
            data = archive.read(name)
            if hashlib.sha256(data).hexdigest() != report["sources"][name]["sha256"]:
                raise ValueError(f"Wrong source for {name}")
            path = directory / name
            path.write_bytes(data)
            model = ifcopenshell.open(str(path))
            logger = ifcopenshell.validate.json_logger()
            ifcopenshell.validate.validate(model, logger)
            if logger.statements or model.schema != "IFC4":
                raise ValueError(f"Invalid model {name}")
            (element,) = model.by_type("IfcElement")
            if element.GlobalId != report["sources"][name]["global_id"]:
                raise ValueError(f"Incorrect GlobalId for {name}")

    settings = ClashSettings()
    settings.logger = logging.getLogger("ifc-example")
    for name, key, expected in [
        ("duct.ifc", "beam_vs_duct", 1),
        ("clear.ifc", "beam_vs_raised_duct", 0),
    ]:
        case = {
            "name": name,
            "a": [{"file": str(directory / "beam.ifc")}],
            "b": [{"file": str(directory / name)}],
            "mode": "intersection",
            "tolerance": 0.001,
            "check_all": True,
        }
        Clasher(settings).process_clash_set(case)
        clashes = list(case["clashes"].values())
        if len(clashes) != expected or len(report[key]) != expected:
            raise ValueError(f"Wrong clash count in {name}")
        if expected:
            hit = clashes[0]
            if (
                {hit["a_global_id"], hit["b_global_id"]} != set(report[key][0]["global_ids"])
                or hit["type"] != "pierce"
                or not math.isclose(hit["distance"], 0.4, abs_tol=0.001)
            ):
                raise ValueError("Unexpected IfcClash pair or witness span")
    print(json.dumps({"ifcclash": version("ifcclash"), "verified": report}, indent=2))


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        verify(Path(folder))
