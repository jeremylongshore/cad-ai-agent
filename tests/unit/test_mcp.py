"""Read-only session limits and a real stdio client against an installed command."""

import hashlib
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import anyio
import pytest
from mcp import Client, ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from cad_dxf_agent.cli import mcp_server, mcp_workspace
from cad_dxf_agent.cli.mcp_contract import MAX_CACHED, MODERN_PROTOCOL, PAGE, PROTOCOL, TOOLS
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


def test_windows_file_times_are_comparable_and_still_detect_changes(drawings, monkeypatch):
    real = mcp_workspace.os
    times = iter([20, 20, 20, 21])

    def stat_view(info, change):
        fields = ("st_mode", "st_nlink", "st_size", "st_dev", "st_ino", "st_mtime_ns")
        return SimpleNamespace(
            **{field: getattr(info, field) for field in fields},
            st_birthtime_ns=10,
            st_ctime_ns=change,
        )

    lstat = Path.lstat
    monkeypatch.setattr(Path, "lstat", lambda path: stat_view(lstat(path), 10))
    windows = SimpleNamespace(**vars(real))
    windows.name = "nt"
    windows.fstat = lambda fd: stat_view(real.fstat(fd), next(times))
    monkeypatch.setattr(mcp_workspace, "os", windows)
    ws = Workspace(drawings, ["issued.dxf"])
    with pytest.raises(AccessError, match="changed during read"):
        ws.recheck(list(ws.sources.values()))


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

    monkeypatch.setenv("CAD_LLM_API_KEY", "fixture-only")
    monkeypatch.setenv("USERPROFILE", str(drawings))

    async def launch(command, **kwargs):
        assert command[0] == sys.executable
        env = kwargs["env"]
        assert "CAD_LLM_API_KEY" not in env
        for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP"):
            assert env[key] == str(kwargs["cwd"]) and env[key] != str(drawings)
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
            assert (await client.initialize()).protocol_version == PROTOCOL
            tools = (await client.list_tools()).tools
            assert {t.name for t in tools} == set(TOOLS)
            assert all(
                t.annotations.read_only_hint
                and t.input_schema["additionalProperties"] is False
                and t.output_schema
                for t in tools
            )
            first = (await client.call_tool("list_sources", {"limit": 1})).structured_content
            assert first["next_offset"] == 1
            assert [s["filename"] for s in first["sources"]] == ["issued.dxf"]
            key = first["sources"][0]["source_id"]
            for args in (
                {"drawing": "../outside.dxf"},
                {"drawing": "0" * 32},
                {"drawing": key, "approve": True},
            ):
                denied = await client.call_tool("analyze", args)
                assert denied.is_error and str(drawings) not in denied.content[0].text
            reply = await client.call_tool("analyze", {"drawing": key})
            assert not reply.is_error, reply.content
            assert json.loads(reply.content[0].text) == reply.structured_content
            assert reply.structured_content["value"]["entity_count"] > 0
            assert str(drawings) not in reply.content[0].text
            assert (drawings / names[0]).read_bytes() == (OFFICE / names[0]).read_bytes()
            (drawings / names[0]).write_bytes(b"replaced")
            stale = await client.call_tool("analyze", {"drawing": key})
            assert stale.is_error and "changed" in stale.structured_content["reason"]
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
            for s in (await client.call_tool("list_sources", {})).structured_content["sources"]
        }

        async def compare(name, params, expected):
            reply = await client.call_tool(name, params)
            data = reply.structured_content
            assert not reply.is_error, data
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
        assert wrong.is_error
        assert wrong.structured_content["warnings"] == [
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
        assert refused.is_error
    assert {p.name: p.read_bytes() for p in drawings.iterdir()} == original


def test_missing_extra_exits_without_protocol_output(drawings, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "mcp", None)
    monkeypatch.setattr(sys, "argv", ["cad-mcp", "--workspace", str(drawings), "issued.dxf"])
    assert mcp_server.main() == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "cad-dxf-agent[mcp]" in output.err


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", [".dxf", ".zip"])
@pytest.mark.parametrize("mode", ["legacy", MODERN_PROTOCOL])
async def test_stdio_host_grant_and_verified_single_delivery(drawings, suffix, mode):
    import re

    import ezdxf
    from mcp.types import ElicitResult

    from cad_dxf_agent.cli.takeoff_exports import open_quantity_packet
    from cad_dxf_agent.core.takeoff_review import verified_source_drawings

    for name in ("piping.pdf", "piping.dxf"):
        shutil.copyfile(ROOT / "tests/fixtures/revision/footprint" / name, drawings / name)
    original = {p.name: p.read_bytes() for p in drawings.iterdir()}
    target = drawings / ("field copy" + suffix)
    params = client_parameters(drawings, list(original))
    params.args[:0] = ["--save-as", str(target)]
    prompts = []

    async def respond(ctx, request):
        prompts.append(request.message)
        if len(prompts) == 1:
            return ElicitResult(action="decline")
        code = re.search(r"enter ([A-F0-9]{6})", request.message)[1]
        return ElicitResult(
            action="accept", content={"confirmation": code if len(prompts) == 3 else "yes"}
        )

    async with Client(params, mode=mode, elicitation_callback=respond) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert not tools["save_as"].annotations.read_only_hint
        assert set(tools["save_as"].input_schema["properties"]) == {"report_id"}
        info = (await client.call_tool("capabilities", {})).structured_content["value"]
        assert (
            info["protocol"]
            == client.protocol_version
            == (PROTOCOL if mode == "legacy" else MODERN_PROTOCOL)
        )
        assert info["save_as"] == suffix and not info["read_only"]
        ids = {
            s["filename"]: s["source_id"]
            for s in (await client.call_tool("list_sources", {})).structured_content["sources"]
        }
        comparison = await client.call_tool(
            "compare_takeoff",
            {"before": ids["issued.dxf"], "after": ids["addendum.dxf"], "unit": "ft"},
        )
        preview = {"pdf": ids["piping.pdf"], "drawing": ids["piping.dxf"], "page": 1, "slot": 1}
        protected = await client.call_tool("review_redline", {**preview, "registered_handle": "3F"})
        ready = await client.call_tool("review_redline", {**preview, "registered_handle": "3E"})
        report, other = (ready, comparison) if suffix == ".dxf" else (comparison, ready)

        def arguments(reply):
            return {"report_id": reply.structured_content["artifact"]["report_id"]}

        args = arguments(report)
        for invalid in (
            arguments(protected),
            arguments(other),
            {**args, "approve": True},
            {**args, "output": "other.dxf"},
            {"report_id": "0" * 32},
        ):
            assert (await client.call_tool("save_as", invalid)).is_error
        assert not prompts
        for _ in range(2):
            assert (await client.call_tool("save_as", args)).is_error
            assert not target.exists()
        reply = await client.call_tool("save_as", args)
        assert not reply.is_error, reply.structured_content
        receipt = reply.structured_content["value"]
        assert receipt["report_sha256"] == report.structured_content["artifact"]["sha256"]
        assert receipt["sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()
        assert receipt["byte_length"] == target.stat().st_size
        assert str(drawings) not in reply.content[0].text
        assert receipt["report_sha256"] in prompts[-1]
        assert json.dumps(str(target)) in prompts[-1]
        assert all(s["sha256"] in prompts[-1] for s in report.structured_content["sources"])
        if suffix == ".dxf":
            assert receipt["affected_handle"] == "3E"
            assert '"dx": 8.0' in prompts[-1] and '"dy": -3.0' in prompts[-1]
            doc = ezdxf.readfile(target)
            pipe = doc.entitydb["3E"].dxf
            assert pipe.start == (419, 1481, 0) and pipe.end == (447, 1523, 0)
            survey = doc.entitydb["3F"].dxf
            assert survey.start == (454, 1490, 0) and survey.end == (400, 1526, 0)
            assert doc.layers.get("Survey").is_locked()
        else:
            assert receipt["pending_rows"] == 4 and "pending" in prompts[-1]
            with open_quantity_packet(target, require_manifest=True) as (review, before, after):
                assert not review.actions
                with verified_source_drawings(review, before, after):
                    assert (
                        review.schedule.model_dump(mode="json")
                        == comparison.structured_content["value"]
                    )
        stamp = target.stat().st_mtime_ns
        assert (
            await client.call_tool("save_as", args)
        ).structured_content == reply.structured_content
        assert (await client.call_tool("save_as", arguments(other))).is_error
        assert stamp == target.stat().st_mtime_ns
        target.write_bytes(b"replaced")
        assert (await client.call_tool("save_as", args)).is_error
        assert target.read_bytes() == b"replaced"
        target.unlink()
        assert (await client.call_tool("save_as", args)).is_error
        assert len(prompts) == 3
    assert {p.name: p.read_bytes() for p in drawings.iterdir()} == original


def test_fixed_destination_rejects_existing_files_and_changed_directory(drawings):
    from cad_dxf_agent.cli.mcp_output import Destination

    out = drawings / "out"
    out.mkdir()
    link = drawings / "alias"
    link.symlink_to(out, target_is_directory=True)
    (out / "busy.zip").symlink_to(drawings / "missing")
    for path in (
        Path("relative.zip"),
        drawings / "issued.dxf",
        out / "busy.zip",
        link / "new.zip",
        out / ".hidden.dxf",
        out / "new.json",
    ):
        with pytest.raises(AccessError):
            Destination(path)
    fixed = Destination(out / "new.zip")
    out.rename(drawings / "moved")
    out.mkdir()
    with pytest.raises(AccessError, match="directory changed"):
        fixed.check_new()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["source", "occupied", "expiry", "corrupt", "cancel", "timeout"])
async def test_save_revalidates_after_approval(drawings, monkeypatch, change):
    from cad_dxf_agent.cli import mcp_output

    target = drawings / "field.zip"
    workspace = Workspace(drawings, ["issued.dxf", "addendum.dxf"])
    session = mcp_server.Session(workspace, 10, mcp_output.Destination(target))
    before, after = workspace.sources
    clock = [1.0]
    monkeypatch.setattr(mcp_output, "monotonic", lambda: clock[0])
    monkeypatch.setattr(mcp_server, "monotonic", lambda: clock[0])
    if change == "timeout":
        monkeypatch.setattr(mcp_server, "APPROVAL_SECONDS", 0.01)

    async def simulate(root, timeout):
        if not (root / "approved.json").exists():
            return {"value": {"rows": [], "unit": "ft"}, "warnings": []}
        assert (root / "approved.json").read_text() == '{"rows":[],"unit":"ft"}'
        (root / "verified.zip").write_bytes(b"payload")
        if change == "source":
            (drawings / "issued.dxf").write_bytes(b"updated while replaying")
        if change == "occupied":
            target.write_bytes(b"other writer")
        if change == "expiry":
            clock[0] += 121
        digest = hashlib.sha256(b"wrong" if change == "corrupt" else b"payload").hexdigest()
        return {"value": {"sha256": digest}}

    monkeypatch.setattr(mcp_server, "_run_worker", simulate)
    report = await session.call("compare_takeoff", {"before": before, "after": after, "unit": "ft"})
    args = {"report_id": report.artifact.report_id}

    async def approve(message):
        with pytest.raises(AccessError, match="active"):
            await session.call("save_as", args, approve)
        if change in {"timeout", "cancel"}:
            await anyio.sleep_forever()
        return True

    if change == "cancel":
        with anyio.move_on_after(0.05) as cancelled:
            await session.call("save_as", args, approve)
        assert cancelled.cancelled_caught
    else:
        reason = {
            "source": "changed",
            "occupied": "exists",
            "expiry": "expired",
            "corrupt": "verification",
            "timeout": "timed out",
        }[change]
        with pytest.raises(AccessError, match=reason):
            await session.call("save_as", args, approve)
    assert session.destination.receipt is None and not session._busy
    assert not list(drawings.glob(".cad-*"))
    if change == "occupied":
        assert target.read_bytes() == b"other writer"
    else:
        assert not target.exists()


@pytest.mark.parametrize("change", ["swap", "alter", "occupied", "expired"])
def test_final_publish_never_replaces_a_competing_entry(drawings, change):
    from cad_dxf_agent.cli.mcp_contract import Result
    from cad_dxf_agent.cli.mcp_output import Destination

    staged = drawings / "issued.dxf"
    output = drawings / "checked.dxf"
    destination = Destination(output)
    receipt = Result(
        operation="save_as",
        sources=[],
        status="complete",
        value={"sha256": hashlib.sha256(staged.read_bytes()).hexdigest()},
    )

    def last_check():
        temp = next(drawings.glob(".cad-*"))
        if change == "occupied":
            output.write_bytes(b"concurrent edit")
        elif change == "expired":
            raise AccessError("expired")
        elif change == "swap":
            temp.unlink()
            temp.symlink_to(staged)
        else:
            temp.write_bytes(b"altered")

    with pytest.raises(AccessError):
        destination.publish(staged, receipt, last_check)
    assert destination.receipt is None and not list(drawings.glob(".cad-*"))
    if change == "occupied":
        assert output.read_bytes() == b"concurrent edit"
    else:
        assert not output.exists()


@pytest.mark.asyncio
async def test_additional_protected_layer_in_worker(drawings):
    for name in ("piping.pdf", "piping.dxf"):
        shutil.copyfile(ROOT / "tests/fixtures/revision/footprint" / name, drawings / name)
    output = drawings / "blocked.dxf"
    params = client_parameters(drawings, ["piping.pdf", "piping.dxf"])
    params.args[:0] = ["--save-as", str(output)]
    params.env = {"CAD_PROTECTED_LAYERS": "Pipes"}
    async with (
        stdio_client(params) as (reader, writer),
        ClientSession(reader, writer) as client,
    ):
        await client.initialize()
        pdf, drawing = (await client.call_tool("list_sources", {})).structured_content["sources"]
        reply = await client.call_tool(
            "review_redline",
            {
                "pdf": pdf["source_id"],
                "drawing": drawing["source_id"],
                "page": 1,
                "slot": 1,
                "registered_handle": "3E",
            },
        )
        assert reply.structured_content["status"] == "review"
        assert reply.structured_content["value"]["operation"] is None
        denied = await client.call_tool(
            "save_as", {"report_id": reply.structured_content["artifact"]["report_id"]}
        )
        assert denied.is_error
    assert not output.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["state", "report", "message", "expiry", "superseded", "extra"])
async def test_modern_export_form_cannot_be_reused(change, monkeypatch):
    import re

    from mcp import types

    from cad_dxf_agent.cli import mcp_approval, mcp_output

    clock = [200.0]
    monkeypatch.setattr(mcp_output, "monotonic", lambda: clock[0])
    monkeypatch.setattr(mcp_approval, "monotonic", lambda: clock[0])
    approval = mcp_approval.HostApproval()
    client = SimpleNamespace(elicitation=SimpleNamespace(form={}))
    context = SimpleNamespace(
        protocol_version=MODERN_PROTOCOL, session=SimpleNamespace(client_capabilities=client)
    )
    params = types.CallToolRequestParams(name="save_as", arguments={"report_id": "a" * 32})
    with pytest.raises(mcp_approval.FormRequiredError) as prompt:
        await approval.confirm(context, params, "Original export")
    form = prompt.value.result
    code = re.search(r"enter ([A-F0-9]{6})", form.input_requests["export"].params.message)[1]
    accepted = types.ElicitResult(action="accept", content={"confirmation": code})
    reply = types.CallToolRequestParams(
        name="save_as",
        arguments=params.arguments,
        request_state=form.request_state,
        input_responses={"export": accepted},
    )
    original = reply.model_copy(deep=True)
    message = "Original export"
    if change == "state":
        reply.request_state = "other session"
    elif change == "report":
        reply.arguments = {"report_id": "b" * 32}
    elif change == "message":
        message = "Another destination"
    elif change == "expiry":
        clock[0] += mcp_output.APPROVAL_SECONDS
    elif change == "superseded":
        with pytest.raises(mcp_approval.FormRequiredError):
            await approval.confirm(context, params, message)
    else:
        reply.input_responses["unrequested"] = accepted
    with pytest.raises(AccessError):
        await approval.confirm(context, reply, message)
    with pytest.raises(AccessError):
        await approval.confirm(context, original, "Original export")
