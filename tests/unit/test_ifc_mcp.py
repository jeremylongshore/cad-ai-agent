"""IFC tools on a local host with zero, one or both optional native readers."""

import json
import os
import shutil
import sys
import sysconfig
from contextlib import asynccontextmanager
from importlib.util import find_spec
from pathlib import Path
from zipfile import ZipFile

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from cad_dxf_agent.bim import inventory_worker
from cad_dxf_agent.bim.bcf import MANIFEST
from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.cli.mcp_contract import IFC_TOOLS

SAMPLES = Path(inventory_worker.__file__).parent / "examples"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/ifc"


@asynccontextmanager
async def host(root, alignment=None):
    files = sorted(f.name for f in root.glob("*.ifc"))
    command = Path(sysconfig.get_path("scripts")) / (
        "cad-mcp.exe" if sys.platform == "win32" else "cad-mcp"
    )
    options = ["--ifc-alignment", alignment] if alignment else []
    params = StdioServerParameters(
        command=str(command),
        args=["--workspace", str(root), "--timeout", "60", *options, *files],
        cwd=root,
    )
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
        await client.initialize()
        sources = (await client.call_tool("list_sources", {})).structured_content["sources"]
        yield client, {s["filename"]: s["source_id"] for s in sources}


async def call(client, name, **args):
    response = await client.call_tool(name, args)
    assert not response.is_error, response.content
    return response.structured_content


@pytest.mark.asyncio
async def test_mcp_ifc_backend_and_inventory(tmp_path, capsys):
    model = tmp_path / "plant.ifc"
    shutil.copyfile(FIXTURES / "plant-mm.ifc", model)
    # An issued model can carry a modification date older than its local copy.
    os.utime(model, (1700000000, 1700000000))
    async with host(tmp_path) as (client, ids):
        tools = (await client.list_tools()).tools
        assert all(t.annotations.read_only_hint for t in tools)
        available = {t.name for t in tools}.intersection(IFC_TOOLS)
        capabilities = (await call(client, "capabilities"))["value"]
        if not find_spec("ifcopenshell"):
            assert not available and capabilities["ifc_backend"] == "unavailable"
            refused = await client.call_tool("ifc_inventory", {"model": ids[model.name]})
            assert refused.is_error and refused.structured_content["status"] == "unavailable"
            return
        if find_spec("OCP"):
            assert available == set(IFC_TOOLS) and capabilities["ifc_backend"] == "solids"
        else:
            assert available == {"ifc_inventory", "ifc_federate"}
            assert capabilities["ifc_backend"] == "inventory"
            denied = await client.call_tool("ifc_clashes", {})
            assert denied.is_error and "bim-solids" in denied.structured_content["reason"]
        assert main(["ifc-inventory", str(model)]) == 0
        expected = json.loads(capsys.readouterr().out)
        reply = await call(client, "ifc_inventory", model=ids[model.name])
        assert reply["value"] == expected and expected["unit"] == "mm"
        model.write_bytes(b"changed")
        stale = await client.call_tool("ifc_inventory", {"model": ids[model.name]})
        assert stale.is_error and "changed" in stale.structured_content["reason"]


@pytest.mark.asyncio
@pytest.mark.parametrize("moving", ["duct.ifc", "clear.ifc"])
async def test_mcp_ifc_host_alignment_matches_cli_and_bcf(tmp_path, capsys, moving):
    pytest.importorskip("ifcopenshell")
    pytest.importorskip("OCP")
    original = {name: (SAMPLES / name).read_bytes() for name in ("beam.ifc", moving)}
    for name, data in original.items():
        (tmp_path / name).write_bytes(data)
    pair = [str(tmp_path / name) for name in original]
    args = [
        "ifc-clashes",
        *pair,
        "--shared-frame",
        "--clearance-m",
        "0.01",
        "--touch-policy",
        "allow",
    ]
    assert main(args) == 0
    preview = json.loads(capsys.readouterr().out)
    key = preview["alignment_id"]
    policy = {"clearance_m": 0.01, "touch_policy": "allow"}
    async with host(tmp_path) as (client, ids):
        frame = {"reference": ids["beam.ifc"], "moving": ids[moving], "frame": "shared"}
        check = await call(client, "ifc_federate", **frame)
        assert check["status"] == "review" and check["value"]["alignment_id"] == key
        denied = await client.call_tool("ifc_clashes", {**frame, "confirmation": key})
        assert denied.is_error
        pending = await call(client, "ifc_clashes", **frame, **policy)
        assert pending["value"] == {"report": preview, "bcf_topics": None}
        assert pending["status"] == "review" and preview["violation_count"] is None

    args.extend(["--confirm-alignment", key])
    assert main(args) == 0
    expected = json.loads(capsys.readouterr().out)
    bcf = tmp_path / "issues.bcf"
    assert main([*args, "--output", str(bcf)]) == 0
    with ZipFile(bcf) as archive:
        topics = json.loads(archive.read(MANIFEST))["topics"]
    async with host(tmp_path, key) as (client, ids):
        frame = {"reference": ids["beam.ifc"], "moving": ids[moving], "frame": "shared"}
        reply = await call(client, "ifc_clashes", **frame, **policy)
        assert reply["status"] == "complete"
        assert reply["value"] == {"report": expected, "bcf_topics": topics}
        assert expected["violation_count"] == len(topics) == int(moving == "duct.ifc")
        changed = {**frame, "frame": [1, 0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0]}
        stale = await call(client, "ifc_clashes", **changed)
        assert stale["status"] == "review" and stale["value"]["report"]["violation_count"] is None
        assert stale["value"]["bcf_topics"] is None
    assert {p.name: p.read_bytes() for p in tmp_path.glob("*.ifc")} == original


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", [False, True])
async def test_mcp_ifc_independent_identities_and_missing_geometry(tmp_path, capsys, missing):
    pytest.importorskip("ifcopenshell")
    pytest.importorskip("OCP")
    if missing:
        fixed, moving = "beam.ifc", "duct.ifc"
        shutil.copyfile(SAMPLES / fixed, tmp_path / fixed)
        raw = (SAMPLES / moving).read_bytes()
        (tmp_path / moving).write_bytes(raw.replace(b"#13,#17,", b"#13,$,"))
        args = ["--shared-frame"]
        frame = "shared"
    else:
        fixed, moving = "plant-m.ifc", "plant-mm.ifc"
        for name in (fixed, moving):
            shutil.copyfile(FIXTURES / name, tmp_path / name)
        frame = [0, -1, 0, 6, 1, 0, 0, -13, 0, 0, 1, -0.5]
        args = ["--matrix", *map(str, frame)]
    classes = ["IfcBeam", "IfcDuctSegment"]
    command = [
        "ifc-clashes",
        str(tmp_path / fixed),
        str(tmp_path / moving),
        *args,
        "--classes",
        *classes,
        "--clearance-m",
        "0.05",
    ]
    assert main(command) == 0
    key = json.loads(capsys.readouterr().out)["alignment_id"]
    assert main([*command, "--confirm-alignment", key]) == 0
    expected = json.loads(capsys.readouterr().out)
    async with host(tmp_path, key) as (client, ids):
        reply = await call(
            client,
            "ifc_clashes",
            reference=ids[fixed],
            moving=ids[moving],
            frame=frame,
            classes=classes,
            clearance_m=0.05,
        )
        assert reply["value"] == {"report": expected, "bcf_topics": None}
        if missing:
            assert reply["status"] == "review" and expected["violation_count"] is None
            assert len(expected["exclusions"]) == 1
        else:
            assert reply["status"] == "partial" and "GlobalId" in reply["warnings"][0]
            assert expected["filtered_pairs"] == 2
            (finding,) = expected["results"]
            assert finding["reference"]["source_sha256"] != finding["moving"]["source_sha256"]
            assert finding["evidence"]["common_m3"] == pytest.approx(0.08)
