"""IFC4 identities, unit conversion, rotated placements and isolated CLI handoff."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from cad_dxf_agent.bim import inventory, inventory_worker
from cad_dxf_agent.cli.analyze import main

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ifc"
PLANT = FIXTURES / "plant-m.ifc"
BEAM = "0_UetTsTPVrwikLfltISjn"
DUCT = "14Xn82yFDT$xSYGNZAKkJG"


def test_ifc_inventory_missing_backend(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(inventory, "find_spec", lambda _: None)
    target = tmp_path / "denied.json"
    assert main(["ifc-inventory", str(PLANT), "--output", str(target)]) == 2
    assert "cad-dxf-agent[bim]" in capsys.readouterr().err
    assert not target.exists()


@pytest.mark.parametrize("fault", ["timeout", "crash", "invalid", "digest", "count", "limit"])
def test_ifc_worker_failure_never_publishes(monkeypatch, tmp_path, capsys, fault):
    monkeypatch.setattr(inventory, "find_spec", lambda _: object())
    call = Mock()
    monkeypatch.setattr(subprocess, "run", call)
    if fault == "timeout":
        call.side_effect = subprocess.TimeoutExpired(["worker"], 60)
    elif fault == "crash":
        call.side_effect = subprocess.CalledProcessError(1, ["worker"], stderr=b"private")
    elif fault == "invalid":
        call.return_value.stdout = b"private invalid response"
    elif fault == "limit":
        monkeypatch.setattr(inventory_worker, "MAX_INPUT", 16)
    else:
        report = {
            "schema_version": 1,
            "schema_id": "IFC4",
            "source_sha256": "a" * 64,
            "backend_version": "test",
            "project": {"global_id": BEAM, "name": "Plant", "ifc_class": "IfcProject"},
            "unit": "m",
            "metres_per_unit": 1,
            "element_count": 1 if fault == "count" else 0,
            "review_count": 0,
            "elements": [],
        }
        call.return_value = SimpleNamespace(stdout=json.dumps(report).encode())
    output = tmp_path / "result.json"
    assert main(["ifc-inventory", str(PLANT), "--output", str(output)]) == 2
    streams = capsys.readouterr()
    assert not streams.out and streams.err and "private" not in streams.err
    assert not output.exists()
    if fault == "limit":
        call.assert_not_called()
    else:
        assert call.call_args.kwargs["input"] == PLANT.read_bytes()
        assert call.call_args.kwargs["timeout"] == 60
        assert str(PLANT) not in call.call_args.args[0]
        if fault == "digest":
            assert "source mismatch" in streams.err


@pytest.fixture
def native():
    pytest.importorskip("ifcopenshell")
    return inventory_worker.read_inventory


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("'IFC4'", "'IFC2X3'", "schema"),
        (BEAM, DUCT, "Duplicate GlobalId"),
        (BEAM, "0", "Invalid GlobalId"),
        ("#38=IFCDUCTSEGMENT", "#38=IFCUNKNOWN", "parser"),
        ("#38=IFCDUCTSEGMENT", "#18=IFCDUCTSEGMENT", "parser"),
        ("(#2),#3", "(#2),$", "length unit"),
        (".LENGTHUNIT.,$", ".LENGTHUNIT.,.KILO.", "length unit"),
        ("#8=IFCLOCALPLACEMENT($", "#8=IFCLOCALPLACEMENT(#13", "Cyclic"),
        ("#22,#7,#23", "#22,#7,#7", "Parallel"),
        ("#22,#7,#23", "#22,#7,$", "Incomplete placement"),
        ("(0.,1.,0.)", "(0.,0.,0.)", "Invalid placement direction"),
        ("#27,#12", "#27,#20", "3D local placement"),
        ("#9,(#28)", "#28,(#28)", "Cyclic"),
        ("END-ISO-10303-21;", "", "Incomplete IFC"),
    ],
)
def test_ifc_refuses_ambiguous_or_incomplete_records(native, old, new, message):
    data = PLANT.read_text(encoding="ascii")
    assert old in data
    with pytest.raises(inventory_worker.InventoryError, match=message):
        native(data.replace(old, new).encode())


def test_ifc_review_keeps_unplaced_elements_and_unavailable_properties(native):
    data = PLANT.read_bytes().replace(b"#33,#37", b"$,$").replace(b"IFCIDENTIFIER('D1')", b"$")
    report = native(data)
    assert report["element_count"] == 2 and report["review_count"] == 1
    beam, duct = report["elements"]
    assert not beam["review"]
    assert duct["placement"] is None
    assert duct["review"] == ["Missing Body representation", "Missing placement"]
    assert duct["properties"][0]["value"] is None


def test_ifc_native_limits_and_unattached_element(native, monkeypatch):
    data = PLANT.read_bytes()
    report = native(data.replace(b"(#18,#38)", b"(#18)"))
    assert report["elements"][1]["review"] == ["No containing storey", "No path to project"]
    monkeypatch.setattr(inventory_worker, "MAX_REPORT", 64)
    with pytest.raises(inventory_worker.InventoryError, match="16 MiB"):
        native(data)
    monkeypatch.setattr(inventory_worker, "MAX_ELEMENTS", 1)
    with pytest.raises(inventory_worker.InventoryError, match="10000"):
        native(data)


def test_ifc_inventory_installed_replays_metric_pair(native, tmp_path):
    def run(*args, expected=0):
        result = subprocess.run(
            [sys.executable, "-m", "cad_dxf_agent.cli.analyze", "ifc-inventory", *args],
            cwd=tmp_path,
            capture_output=True,
            timeout=90,
        )
        assert result.returncode == expected, result.stderr
        if expected:
            assert result.stderr and not result.stdout
        return result.stdout

    ids = []
    for unit, scale in [("m", 1), ("mm", 1000)]:
        original = (FIXTURES / f"plant-{unit}.ifc").read_bytes()
        source = tmp_path / f"plant {unit}.ifc"
        source.write_bytes(original)
        dest = tmp_path / "plant.json"
        if unit == "mm":
            assert not run(source, "--output", dest)
            saved = dest.read_bytes()
            run(source, "--output", dest, expected=2)
            assert dest.read_bytes() == saved
        else:
            saved = run(source)
        assert source.read_bytes() == original
        assert str(tmp_path).encode() not in saved
        result = json.loads(saved)
        assert result["unit"] == unit and result["metres_per_unit"] == 1 / scale
        assert result["project"]["name"] == "Mechanical room"
        assert (result["element_count"], result["review_count"]) == (2, 0)
        digest = hashlib.sha256(original).hexdigest()
        ids.append(digest)
        assert result["source_sha256"] == digest
        beam, duct = result["elements"]
        for item, guid, origin in [(beam, BEAM, [9, -2, 4.5]), (duct, DUCT, [11, -3, 5])]:
            assert item["source"] == {"kind": "ifc", "source_sha256": digest, "global_id": guid}
            assert item["storey"]["name"] == "Level 2"
            assert item["representations"][0]["items"] == ["IfcExtrudedAreaSolid"]
            chain = item["placement"]
            assert chain["origin_m"] == origin
            assert [row[3] for row in chain["matrix"]] == [v * scale for v in origin]
            assert [row[:3] for row in chain["matrix"]] == [[0, -1, 0], [1, 0, 0], [0, 0, 1]]
            assert [p["step_id"] for p in chain["steps"]] == [8, 27, 13 if guid == BEAM else 33]
            assert chain["steps"][0]["matrix"][0][3] == 10 * scale
        assert [beam["ifc_class"], duct["ifc_class"]] == ["IfcBeam", "IfcDuctSegment"]
        assert duct["properties"][0]["value"] == "D1"
    assert ids[0] != ids[1]
    source.write_bytes(original.replace(BEAM.encode(), DUCT.encode()))
    target = tmp_path / "rejected.json"
    run(source, "--output", target, expected=2)
    assert not target.exists()
