"""Base installations can check the IFC example boundary without native BIM packages."""

import hashlib
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from cad_dxf_agent.bim import probe
from cad_dxf_agent.cli import ifc_example
from cad_dxf_agent.cli.analyze import main


@pytest.fixture
def report():
    samples = Path(probe.__file__).parent / "examples"
    return {
        "sources": {
            name: {"sha256": hashlib.sha256((samples / name).read_bytes()).hexdigest()}
            for name in probe.SAMPLES
        },
        "beam_vs_duct": [
            {
                "global_ids": [probe.SAMPLES[name][1] for name in ("beam.ifc", "duct.ifc")],
                "type": "pierce",
                "distance_m": 0.4,
                "points_m": [[1.9, 0.8, 2.7], [1.9, 1.2, 2.7]],
            }
        ],
        "beam_vs_raised_duct": [],
    }


@pytest.fixture
def worker(monkeypatch):
    call = Mock()
    monkeypatch.setattr(ifc_example, "find_spec", lambda name: object())
    monkeypatch.setattr(subprocess, "run", call)
    return call


def test_ifc_missing_extra_never_starts_worker(worker, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ifc_example, "find_spec", lambda name: None)
    target = tmp_path / "example.zip"
    assert main(["ifc-example", "--output", str(target)]) == 2
    assert "cad-dxf-agent[bim]" in capsys.readouterr().err
    worker.assert_not_called()
    assert not target.exists()


@pytest.mark.parametrize("failure", ["exit", "timeout", "malformed", "changed"])
def test_ifc_failed_worker_leaves_no_packet(worker, tmp_path, report, failure, capsys):
    if failure == "exit":
        worker.side_effect = subprocess.CalledProcessError(3, ["worker"], stderr=b"private")
    elif failure == "timeout":
        worker.side_effect = subprocess.TimeoutExpired(["worker"], 60)
    elif failure == "malformed":
        worker.return_value.stdout = b"{}"
    else:
        report["sources"]["beam.ifc"]["sha256"] = "changed"
        worker.return_value.stdout = json.dumps(report).encode()
    target = tmp_path / "failed.zip"
    assert main(["ifc-example", "--output", str(target)]) == 2
    assert "private" not in capsys.readouterr().err
    assert not target.exists()


def test_ifc_export_binds_both_revisions_without_overwrite(worker, tmp_path, report, capsys):
    worker.return_value.stdout = json.dumps(report).encode()
    target = tmp_path / "test set.zip"
    args = ["ifc-example", "--output", str(target)]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out) == report
    assert worker.call_args.kwargs["timeout"] == 60
    assert str(target) not in worker.call_args.args[0]
    with ZipFile(target) as packet:
        assert json.loads(packet.read("report.json")) == report
        for name, source in report["sources"].items():
            assert hashlib.sha256(packet.read(name)).hexdigest() == source["sha256"]
    before = target.read_bytes()
    assert main(args) == 2
    assert target.read_bytes() == before


@pytest.mark.parametrize("issue", ["extra", "id", "wrong_type", "wrong_span", "wrong_location"])
def test_ifc_refuses_false_proof(report, issue):
    hit = report["beam_vs_duct"][0]
    if issue == "id":
        hit["global_ids"].reverse()
    elif issue == "wrong_type":
        hit["type"] = "collision"
    elif issue == "wrong_span":
        hit["distance_m"] = 0.004
    elif issue == "wrong_location":
        hit["points_m"][1][2] = 3.2
    with pytest.raises(ValueError):
        probe.verify([hit], [hit] if issue == "extra" else [])


def test_ifc_refuses_unsupported_schema_or_absent_solid():
    backend = Mock()
    model = backend.file.from_string.return_value
    model.schema = "IFC2X3"
    with pytest.raises(ValueError, match="IFC4"):
        probe.parse_sample(backend, "beam.ifc", b"sample")
    model.schema = "IFC4"
    model.by_type.return_value = []
    with pytest.raises(ValueError, match="element count"):
        probe.parse_sample(backend, "beam.ifc", b"sample")
    model.by_type.return_value = [
        SimpleNamespace(
            is_a=lambda: "IfcBeam", GlobalId=probe.SAMPLES["beam.ifc"][1], Representation=None
        )
    ]
    with pytest.raises(ValueError, match="Missing geometry"):
        probe.parse_sample(backend, "beam.ifc", b"sample")
