"""BCF 2.1 interchange, source binding and recipient replay."""

import hashlib
import json
import math
import os
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from cad_dxf_agent.bim import inventory_worker
from cad_dxf_agent.bim.bcf import MANIFEST, REPORT, bcf_members, verify_bcf
from cad_dxf_agent.bim.federation import IDENTITY, Envelope, Model
from cad_dxf_agent.bim.inventory import Identity, Locator
from cad_dxf_agent.bim.solids import Finding, Measurement, Policy, SolidReport, pair_key
from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.cli.packet import publish_packet

SAMPLES = Path(inventory_worker.__file__).parent / "examples"


def model(index):
    sha = str(index) * 64
    source = Locator(kind="ifc", source_sha256=sha, global_id=str(index) * 22)
    item = Envelope(
        source=source,
        ifc_class="IfcBeam",
        name="B1",
        bounds_m=((0, 0, 0), (1, 1, 1)),
        exclusion=None,
    )
    return Model(
        source_sha256=sha,
        project=Identity(global_id="0" * 22, name=None, ifc_class="IfcProject"),
        unit="m",
        backend_version="test",
        elements=(item,),
        eligible=1,
        bounded=1,
    )


@pytest.fixture
def report():
    left, right = model(1), model(2)
    a, b = left.elements[0].source, right.elements[0].source
    evidence = Measurement(
        gap_m=0.2, common_m3=0, contained=None, witnesses_m=((2, 1, 3), (2, 1, 3.2))
    )
    row = Finding(
        pair_id=pair_key(a, b),
        reference=a,
        moving=b,
        evidence=evidence,
        kind="clearance",
        violation=True,
    )
    return SolidReport(
        policy=Policy(clearance_m=0.25),
        alignment_id="a" * 64,
        alignment_confirmed=True,
        moving_to_reference_m=IDENTITY,
        reference=left,
        moving=right,
        ocp_version="test",
        status="complete",
        reasons=(),
        exclusions=(),
        eligible_pairs=1,
        filtered_pairs=0,
        pruned_pairs=0,
        results=(row,),
        violation_count=1,
    )


def test_topic_links_view_sources_and_gap_midpoint(report):
    payload = bcf_members(report)
    manifest = json.loads(payload[MANIFEST])
    finding = report.results[0]
    topic = manifest["topics"][finding.pair_id]
    folder = topic["topic"]
    assert SolidReport.model_validate_json(payload[REPORT]) == report
    for item in manifest["artifacts"]:
        data = payload[item["member"]]
        assert hashlib.sha256(data).hexdigest() == item["sha256"]
        assert len(data) == item["byte_length"]
        assert item["sources"] == [
            "urn:sha256:" + m.source_sha256 for m in (report.reference, report.moving)
        ]
    markup = ET.fromstring(payload[folder + "/markup.bcf"])  # noqa: S314 - generated in this test
    assert markup.find("Topic").get("Guid") == folder
    assert "0.25 m" in markup.findtext("Topic/Description")
    assert markup.find("Viewpoints").get("Guid") == topic["viewpoint"]
    view_file = folder + "/" + markup.findtext("Viewpoints/Viewpoint")
    view = ET.fromstring(payload[view_file])  # noqa: S314 - generated in this test
    assert view.get("Guid") == topic["viewpoint"]
    assert {node.get("IfcGuid") for node in view.findall("Components/Selection/Component")} == {
        "1" * 22,
        "2" * 22,
    }

    def vector(name):
        return [float(node.text) for node in view.find("PerspectiveCamera/" + name)]

    eye, direction, up = map(vector, ("CameraViewPoint", "CameraDirection", "CameraUpVector"))
    assert math.hypot(*direction) == pytest.approx(1)
    assert math.hypot(*up) == pytest.approx(1)
    assert sum(x * y for x, y in zip(direction, up, strict=True)) == pytest.approx(0)
    midpoint = (2, 1, 3.1)
    distance = math.dist(eye, midpoint)
    assert [x + distance * y for x, y in zip(eye, direction, strict=True)] == pytest.approx(
        midpoint
    )


def test_reordered_pair_retains_topic_but_relocated_camera_changes_view(report):
    row = report.results[0]
    reverse = row.model_copy(update={"reference": row.moving, "moving": row.reference})
    swapped = report.model_copy(
        update={"reference": report.moving, "moving": report.reference, "results": (reverse,)}
    )

    def ids(r):
        return json.loads(bcf_members(r)[MANIFEST])["topics"][row.pair_id]

    assert ids(report) == ids(swapped)
    moved = row.evidence.model_copy(update={"witnesses_m": ((4, 2, 1), (4, 2, 1.2))})
    new = ids(report.model_copy(update={"results": (row.model_copy(update={"evidence": moved}),)}))
    assert new["topic"] == ids(report)["topic"]
    assert new["viewpoint"] != ids(report)["viewpoint"]


def test_empty_complete_delivery_and_incomplete_or_ambiguous_refusal(report):
    clear = report.model_copy(update={"results": (), "pruned_pairs": 1, "violation_count": 0})
    assert json.loads(bcf_members(clear)[MANIFEST])["topics"] == {}
    row = report.results[0]
    collision = report.moving.model_copy(update={"elements": report.reference.elements})
    for changes in (
        {"status": "review"},
        {"alignment_confirmed": False},
        {"pruned_pairs": 1},
        {"violation_count": 0},
        {"moving": collision},
        {"results": (row.model_copy(update={"pair_id": "b" * 64}),)},
    ):
        with pytest.raises(ValueError):
            bcf_members(report.model_copy(update=changes))


def test_delivery_replay_all_members_repacking_and_tampering(report, tmp_path):
    payload = bcf_members(report)
    original = tmp_path / "original.bcf"
    publish_packet(original, payload, directories=True)
    verify_bcf(original, report)
    with pytest.raises(FileExistsError):
        publish_packet(original, payload, directories=True)
    repacked = tmp_path / "copy.bcfzip"
    with ZipFile(repacked, "x") as dest:
        for key in reversed(payload):
            dest.writestr(key, payload[key])
    verify_bcf(repacked, report)
    different = report.model_copy(update={"policy": Policy(clearance_m=0.3)})
    with pytest.raises(ValueError):
        verify_bcf(repacked, different)
    for n, key in enumerate(payload):
        bad = tmp_path / f"changed{n}.bcf"
        publish_packet(bad, {**payload, key: payload[key] + b" "})
        with pytest.raises(ValueError):
            verify_bcf(bad, report)
    with ZipFile(repacked, "a") as dest, pytest.warns(UserWarning, match="Duplicate"):
        dest.writestr(REPORT, payload[REPORT])
    with pytest.raises(ValueError, match="Duplicate"):
        verify_bcf(repacked, report)


def test_installed_bcf_export_and_replay(tmp_path, capsys):
    pytest.importorskip("OCP")
    pytest.importorskip("ifcopenshell")
    paths = [SAMPLES / "beam.ifc", SAMPLES / "duct.ifc"]
    before = [p.read_bytes() for p in paths]
    args = ["ifc-clashes", *map(str, paths), "--shared-frame"]
    target = tmp_path / "review.bcf"
    preview = tmp_path / "preview.json"
    assert main([*args, "--output", str(preview)]) == 0
    assert main([*args, "--output", str(target)]) == 2
    assert not target.exists()
    args.extend(["--confirm-alignment", json.loads(preview.read_bytes())["alignment_id"]])
    assert main([*args, "--output", str(target)]) == 0
    assert main([*args, "--verify-bcf", str(target)]) == 0
    assert "Verified 1 BCF issue against both IFC models." in capsys.readouterr().out
    assert [p.read_bytes() for p in paths] == before
    with ZipFile(target) as packet:
        assert json.loads(packet.read(REPORT))["results"][0]["evidence"][
            "common_m3"
        ] == pytest.approx(0.016)
        if schema_dir := os.environ.get("BCF_SCHEMA_DIR"):
            from lxml import etree

            for name in packet.namelist():
                schema = {
                    "bcf.version": "version",
                    "markup.bcf": "markup",
                    "viewpoint.bcfv": "visinfo",
                }.get(Path(name).name)
                if schema:
                    xsd = etree.XMLSchema(file=str(Path(schema_dir) / (schema + ".xsd")))
                    xsd.assertValid(etree.fromstring(packet.read(name)))
