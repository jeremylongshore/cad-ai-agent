"""Read-only session limits and a real stdio client against an installed command."""

import hashlib
import json
import shutil
import sys
from pathlib import Path

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from cad_dxf_agent.cli import mcp_server
from cad_dxf_agent.cli.mcp_contract import MAX_CACHED, PAGE, PROTOCOL, TOOLS
from cad_dxf_agent.cli.mcp_workspace import MAX_BYTES, AccessError, Workspace

ROOT = Path(__file__).resolve().parents[2]
OFFICE = ROOT / "src/cad_dxf_agent/examples/office"


@pytest.fixture
def drawings(tmp_path):
    for name in ("issued.dxf", "addendum.dxf"):
        shutil.copyfile(OFFICE / name, tmp_path / name)
    return tmp_path


def test_workspace_rejects_escapes_links_and_oversized_sources(drawings):
    src = drawings / "issued.dxf"
    (drawings / "linked.dxf").symlink_to(src)
    (drawings / "folder.dxf").mkdir()
    with (drawings / "oversized.dxf").open("wb") as stream:
        stream.truncate(MAX_BYTES + 1)
    for bad in (
        str(src),
        "../issued.dxf",
        r"..\issued.dxf",
        ".env",
        "linked.dxf",
        "oversized.dxf",
        "folder.dxf",
        "file.dxf:other.dxf",
    ):
        with pytest.raises(AccessError):
            Workspace(drawings, [bad])
    with pytest.raises(AccessError):
        Workspace(drawings, ["issued.dxf"] * 2)
    (drawings / "second.dxf").hardlink_to(src)
    with pytest.raises(AccessError):
        Workspace(drawings, [src.name])


def test_worker_rejects_replacement_and_foreign_source_id(drawings):
    ws = Workspace(drawings, ["issued.dxf"])
    other = Workspace(drawings, ["issued.dxf"])
    with pytest.raises(AccessError, match="Unknown source"):
        ws.validate(other.sources)
    (drawings / "addendum.dxf").replace(drawings / "issued.dxf")
    with pytest.raises(AccessError, match="changed"):
        ws.validate(ws.sources)


@pytest.mark.asyncio
async def test_pagination_cache_bounds_and_stale_replay(drawings, monkeypatch):
    ws = Workspace(drawings, ["issued.dxf"])
    session = mcp_server.Session(ws, 30)
    key = next(iter(ws.sources))

    async def large(root, timeout):
        assert (root / "drawing/issued.dxf").read_bytes() == (OFFICE / "issued.dxf").read_bytes()
        return {"value": {"detail": "ö" * PAGE}, "warnings": ["gap"]}

    monkeypatch.setattr(mcp_server, "_run_worker", large)
    result = await session.call("analyze", {"drawing": key})
    assert result.status == "partial" and result.value is None and result.next_offset == 1
    artifact = result.artifact
    data = ""
    for i in range(artifact.pages):
        part = await session.call("read_report", {"report_id": artifact.report_id, "page": i})
        assert len(part.chunk) <= PAGE
        data += part.chunk
    assert part.next_offset is None
    assert hashlib.sha256(data.encode()).hexdigest() == artifact.sha256
    assert json.loads(data) == {"detail": "ö" * PAGE}
    with pytest.raises(AccessError, match="outside"):
        await session.call("read_report", {"report_id": artifact.report_id, "page": artifact.pages})
    for _ in range(MAX_CACHED):
        last = await session.call("analyze", {"drawing": key})
    with pytest.raises(AccessError, match="expired"):
        await session.call("read_report", {"report_id": artifact.report_id, "page": 0})
    (drawings / "issued.dxf").write_bytes(b"new")
    with pytest.raises(AccessError, match="changed"):
        await session.call("read_report", {"report_id": last.artifact.report_id, "page": 0})


@pytest.mark.asyncio
async def test_cancel_and_timeout_reap_child_before_job_cleanup(drawings, monkeypatch):
    original = anyio.open_process
    processes = []
    started = anyio.Event()

    async def launch(command, **kwargs):
        assert command[0] == sys.executable
        process = await original(
            [sys.executable, "-I", "-c", "import time; time.sleep(60)"], **kwargs
        )
        processes.append((process, kwargs["cwd"]))
        started.set()
        return process

    monkeypatch.setattr(anyio, "open_process", launch)
    workspace = Workspace(drawings, ["issued.dxf"])
    session = mcp_server.Session(workspace, 1)
    args = {"drawing": next(iter(workspace.sources))}
    async with anyio.create_task_group() as group:
        group.start_soon(session.call, "analyze", args)
        await started.wait()
        with pytest.raises(AccessError, match="active"):
            await session.call("analyze", args)
        group.cancel_scope.cancel()
    with pytest.raises(TimeoutError):
        await session.call("analyze", args)
    assert len(processes) == 2
    assert all(proc.returncode is not None and not folder.exists() for proc, folder in processes)
    assert (await session.call("list_sources", {})).sources


def client_parameters(root, names):
    command = Path(sys.executable).parent / (
        "cad-mcp.exe" if sys.platform == "win32" else "cad-mcp"
    )
    return StdioServerParameters(
        command=str(command), args=["--workspace", str(root), *names], cwd=root
    )


@pytest.mark.asyncio
async def test_stdio_protocol_and_read_only_summary(drawings):
    names = ["issued.dxf", "addendum.dxf"]
    with (drawings / "stderr").open("w") as log:
        async with (
            stdio_client(client_parameters(drawings, names), errlog=log) as (read, write),
            ClientSession(read, write) as client,
        ):
            assert (await client.initialize()).protocolVersion == PROTOCOL
            tools = (await client.list_tools()).tools
            assert {t.name for t in tools} == set(TOOLS)
            assert all(
                t.annotations.readOnlyHint
                and t.inputSchema["additionalProperties"] is False
                and t.outputSchema
                for t in tools
            )
            first = (await client.call_tool("list_sources", {"limit": 1})).structuredContent
            assert first["next_offset"] == 1
            assert [s["filename"] for s in first["sources"]] == ["issued.dxf"]
            key = first["sources"][0]["source_id"]
            for args in (
                {"drawing": "../outside.dxf"},
                {"drawing": "0" * 32},
                {"drawing": key, "approve": True},
            ):
                denied = await client.call_tool("analyze", args)
                assert denied.isError and str(drawings) not in denied.content[0].text
            reply = await client.call_tool("analyze", {"drawing": key})
            assert not reply.isError, reply.content
            assert json.loads(reply.content[0].text) == reply.structuredContent
            assert reply.structuredContent["value"]["entity_count"] > 0
            assert str(drawings) not in reply.content[0].text
            assert (drawings / names[0]).read_bytes() == (OFFICE / names[0]).read_bytes()
            (drawings / names[0]).write_bytes(b"replaced")
            stale = await client.call_tool("analyze", {"drawing": key})
            assert stale.isError and "changed" in stale.structuredContent["reason"]
    assert not (drawings / "stderr").read_text()


@pytest.mark.asyncio
async def test_pdf_capability_without_optional_reader(drawings, monkeypatch):
    ws = Workspace(drawings, ["issued.dxf"])
    session = mcp_server.Session(ws, 30)
    key = next(iter(ws.sources))
    monkeypatch.setattr(mcp_server, "find_spec", lambda _: None)
    info = await session.call("capabilities", {})
    assert info.value["pdf_measure_and_redlines"] is False
    result = await session.call(
        "review_redline", {"pdf": key, "drawing": key, "page": 1, "slot": 1}
    )
    assert result.status == "unavailable" and "convert" in result.reason


@pytest.mark.asyncio
async def test_stdio_matches_cli_for_signed_rows_pdf_and_locked_target(drawings, capsys):
    from cad_dxf_agent.cli.analyze import main

    def cli(*args, code=0):
        assert main(list(map(str, args))) == code
        log = capsys.readouterr()
        if code == 2:
            return log.err.strip().removeprefix("cad-analyze: ")
        return json.loads(log.out)

    for name in ("slab.pdf", "addendum.pdf"):
        shutil.copyfile(OFFICE.parent / "slab" / name, drawings / name)
    for name in ("piping.pdf", "piping.dxf"):
        shutil.copyfile(ROOT / "tests/fixtures/revision/footprint" / name, drawings / name)
    pdf = drawings / "slab.pdf"
    scale = drawings / "scale.json"
    assert (
        main(
            [
                "calibrate-pdf",
                str(pdf),
                "--unit",
                "ft",
                "--distance",
                "40",
                "--output",
                str(scale),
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
            ]
        )
        == 0
    )
    capsys.readouterr()
    before, after = drawings / "issued.dxf", drawings / "addendum.dxf"
    original = {p.name: p.read_bytes() for p in drawings.iterdir()}
    async with (
        stdio_client(client_parameters(drawings, list(original))) as (reader, writer),
        ClientSession(reader, writer) as client,
    ):
        await client.initialize()
        ids = {
            s["filename"]: s["source_id"]
            for s in (await client.call_tool("list_sources", {})).structuredContent["sources"]
        }

        async def compare(name, params, expected):
            reply = await client.call_tool(name, params)
            data = reply.structuredContent
            assert not reply.isError, data
            assert data["value"] == expected and str(drawings) not in reply.content[0].text
            for s in data["sources"]:
                assert s["sha256"] == hashlib.sha256(original[s["filename"]]).hexdigest()
            return data

        pair = {"before": ids[before.name], "after": ids[after.name]}
        await compare("match_sheets", pair, cli("match-sheets", before, after, "--json"))
        change = await compare(
            "compare_takeoff",
            {**pair, "unit": "ft"},
            cli("compare-takeoff", before, after, "--unit", "ft", "--json"),
        )
        deltas = {r["scope"]: r["delta"] for r in change["value"]["rows"]}
        assert deltas["PARTITIONS"] == 20 and deltas["OUTLET"] == 1

        params = {
            "pdf": ids[pdf.name],
            "calibration": ids[scale.name],
            "kind": "path",
            "page": 1,
            "unit": "ft",
            "vertices": [[100, 120], [500, 120], [500, 420]],
        }
        args = [
            "--calibration",
            scale,
            "--unit",
            "ft",
            "--vertex",
            100,
            120,
            "--vertex",
            500,
            120,
            "--vertex",
            500,
            420,
            "--json",
        ]
        run = await compare("pdf_measure", params, cli("measure-path-pdf", pdf, *args))
        assert run["value"]["physical_length"] == 70
        wrong = await client.call_tool("pdf_measure", {**params, "pdf": ids["addendum.pdf"]})
        assert wrong.isError
        assert wrong.structuredContent["warnings"] == [
            cli("measure-path-pdf", drawings / "addendum.pdf", *args, code=2)
        ]
        for handle, status, code in (("3E", "complete", 0), ("3F", "review", 1)):
            preview = {
                "pdf": ids["piping.pdf"],
                "drawing": ids["piping.dxf"],
                "page": 1,
                "slot": 1,
                "registered_handle": handle,
            }
            response = await compare(
                "review_redline",
                preview,
                cli(
                    "review-redline",
                    drawings / "piping.pdf",
                    drawings / "piping.dxf",
                    "--page",
                    1,
                    "--slot",
                    1,
                    "--registered-handle",
                    handle,
                    code=code,
                ),
            )
            assert response["status"] == status
            assert (response["value"]["operation"] is None) == (code == 1)
        refused = await client.call_tool(
            "review_redline", {**preview, "approve": True, "output": "out.dxf"}
        )
        assert refused.isError
    assert {p.name: p.read_bytes() for p in drawings.iterdir()} == original


def test_missing_extra_exits_without_protocol_output(drawings, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "mcp", None)
    monkeypatch.setattr(sys, "argv", ["cad-mcp", "--workspace", str(drawings), "issued.dxf"])
    assert mcp_server.main() == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "cad-dxf-agent[mcp]" in output.err
