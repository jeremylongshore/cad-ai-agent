"""Relocate and independently reopen the exact native members of a verified set."""

import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import ezdxf
import pytest
from ezdxf import units, xref

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.core.xref_graph import XrefRequest, package_xrefs, resolve_xrefs

SETS = Path(__file__).parents[1] / "fixtures/revision/xrefs"


def test_package_directory_and_relocate_with_native_readback(tmp_path):
    original = tmp_path / "project"
    with ZipFile(SETS / "project.zip") as z:
        z.extractall(original)
    report = tmp_path / "review.json"
    args = ["xrefs", "site.dxf", "--root", str(original)]
    assert main([*args, "--output", str(report)]) == 0
    packet = tmp_path / "set.zip"
    assert main([*args, "--verify", str(report), "--package", str(packet)]) == 0
    previous = packet.read_bytes()
    assert main([*args, "--package", str(packet)]) == 2
    assert previous == packet.read_bytes()
    moved = packet.rename(tmp_path / "relocated steel.zip")
    assert main(["xrefs", "--archive", str(moved), "--verify", str(report)]) == 0
    reopened = tmp_path / "recipient"
    with ZipFile(moved) as z:
        assert set(z.namelist()) == {
            "site.dxf",
            "discipline/frame.dxf",
            "steel/rail.dxf",
            "survey/rail.dxf",
            "drawing-set.json",
        }
        z.extractall(reopened)
        manifest = json.loads(z.read("drawing-set.json"))
        assert manifest["links"] == json.loads(report.read_bytes())
        for source in manifest["links"]["drawings"]:
            name = source["path"]
            data = z.read(name)
            assert len(data) == manifest["sizes"][name]
            assert (original / name).read_bytes() == data
            assert hashlib.sha256(data).hexdigest() == source["sha256"]
            assert ezdxf.readfile(reopened / name).units == units.MM
    assert main(["xrefs", "--root", str(reopened), "--verify", str(report)]) == 0
    frame = ezdxf.readfile(reopened / "discipline/frame.dxf")
    assert frame.blocks["Steel"].block.dxf.xref_path == "../steel/rail.dxf"
    assert frame.modelspace()[0].dxf.xscale == -1
    assert ezdxf.readfile(reopened / "survey/rail.dxf").layers.get("Survey").is_locked()


def test_explicit_legacy_remap_survives_without_reading_external_paths(tmp_path):
    site = ezdxf.new(units=units.MM)
    old = r"C:\Issued\child.dxf"
    xref.attach(site, block_name="Base", filename=old)
    site.saveas(tmp_path / "site.dxf")
    ezdxf.new(units=units.MM).saveas(tmp_path / "part.dxf")
    packet = tmp_path / "remap.zip"
    args = ["xrefs", "site.dxf", "--root", str(tmp_path), "--package", str(packet)]
    assert main(args) == 2 and not packet.exists()
    assert main([*args, "--remap", old, "part.dxf"]) == 0
    report = resolve_xrefs(XrefRequest(host="", archive=packet))
    assert report.references[0].remapped and report.references[0].target == "part.dxf"
    assert main(["xrefs", "--archive", str(packet), "--remap", old, "other.dxf"]) == 2


@pytest.mark.parametrize("mode", ["missing", "replaced", "added", "changed_transform", "host"])
def test_package_rejects_altered_delivery(tmp_path, mode):
    good = tmp_path / "good.zip"
    source = XrefRequest(host="site.dxf", archive=SETS / "repaired.zip")
    package_xrefs(source, resolve_xrefs(source), good)
    with ZipFile(good) as z:
        members = {name: z.read(name) for name in z.namelist()}
    if mode == "missing":
        del members["steel/rail.dxf"]
    elif mode == "replaced":
        with ZipFile(SETS / "extended.zip") as z:
            members["steel/rail.dxf"] = z.read("steel/rail.dxf")
    elif mode == "added":
        members["unrelated.txt"] = b"ignored?"
    else:
        manifest = json.loads(members["drawing-set.json"])
        if mode == "host":
            manifest["links"]["host"] = "survey/rail.dxf"
        else:
            manifest["links"]["references"][1]["to_host"][0][3] += 10
        members["drawing-set.json"] = json.dumps(manifest, separators=(",", ":")).encode()
    bad = tmp_path / "altered.zip"
    with ZipFile(bad, "x") as z:
        for name, data in members.items():
            z.writestr(name, data)
    output = tmp_path / "invalid.zip"
    assert main(["xrefs", "--archive", str(bad), "--package", str(output)]) == 2
    assert not output.exists()


def test_sidecar_replaced_after_review_does_not_publish(tmp_path):
    with ZipFile(SETS / "repaired.zip") as z:
        z.extractall(tmp_path)
    request = XrefRequest(host="site.dxf", root=tmp_path)
    links = resolve_xrefs(request)
    with ZipFile(SETS / "extended.zip") as z:
        (tmp_path / "steel/rail.dxf").write_bytes(z.read("steel/rail.dxf"))
    target = tmp_path / "out.zip"
    with pytest.raises(ReviewError, match="changed"):
        package_xrefs(request, links, target)
    assert not target.exists()
