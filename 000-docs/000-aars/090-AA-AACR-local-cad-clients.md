# Reviewing a local drawing from two agent clients

## Owner report

A reviewer can compare approved drawings, check a proposed redline and save one
new copy through a trusted host. Both clients reproduced the pipe move while the
adjacent survey line stayed locked. For coordination, the raised duct had zero
clashes. Removing its body instead produced an exclusion and no count. Recording
that difference keeps an unreadable part from passing as clear.

Use the [local client guide](../../README.md#inspect-selected-drawings-from-an-mcp-client).
Keep the default read-only setup unless a person controls the host form and the
output directory. The trials used scripted responses with synthetic files.
They do not establish field accuracy, time saved or the behavior of a particular
commercial assistant.

| Record | Evidence |
| --- | --- |
| Scope | Routine epic report, CAD template 1.0.0. Codex ran the local client work on 26 December 2026, 10:39–11:47 UTC. The operator retains restricted logs and traces. |
| Acceptance | cad-dxf-agent-7xr.1 through 7xr.4. Two independent clients reproduce CLI evidence and refusals without a shell or source edits. |
| Revisions | Started at 9ae735e. [Read-only tools](https://github.com/jeremylongshore/cad-ai-agent/pull/452) tested at 01145c9 and merged at e0de5b1. [Controlled output](https://github.com/jeremylongshore/cad-ai-agent/pull/453) tested at c2c5838 and merged at a8f53a2. [IFC candidate](https://github.com/jeremylongshore/cad-ai-agent/pull/454) tested at 9a083df. |
| Review | Awaiting review. No new release or deployment. |

## What changed and why

The operator chooses files at launch. Each session replaces paths with opaque IDs.
The default tools inspect and preview. Allowing a model to supply an approval
flag or output path would give a drawing comment influence over the save.
The host chooses the path and presents a separate confirmation form.
The server checks the source bytes, proposal, expiry and directory again before
publishing. The host must collect the decision independently. A host that answers
forms automatically can defeat this separation.

The IFC reader keeps both model hashes with each element ID. Two plant models
reuse IDs. The measured containment remains available, and the reader withholds
the ambiguous viewpoint. Coordinators can trace an unambiguous pair to the
same topic and viewpoint GUIDs as the CLI's BCF file.

## Verification evidence

Linux, Python 3.12, Python MCP SDK 1.30.0 and TypeScript SDK 1.32.3 on Node 22.
The clients used standard input and output. No model, converter substitute or
customer drawing was required.

| Criterion | Expected | Observed | Command and environment | Tested SHA | Evidence link | Result |
| --- | --- | --- | --- | --- | --- | --- |
| Selected inputs and reports | Same evidence as CLI, originals intact | 16 cases per client, nine input hashes unchanged, wrong calibration rejected | Installed stdio clients and cad-analyze | c2c5838 | [Client trial](../083-AT-ADEC-bim-and-agent-boundaries.md#local-client-trial) | PASS |
| Approved edit | Move 3E by (8, −3) only | Endpoints (419, 1481) and (447, 1523), 3F unchanged and locked | Reopened native DXFs from MCP and review-redline | c2c5838 | [Export trial](../083-AT-ADEC-bim-and-agent-boundaries.md#host-confirmation-trial) | PASS |
| Packet and retries | Four pending rows and one delivery | +20 ft and +1 ea, repeated receipt, unchanged timestamp | cad-analyze review-takeoff review.zip | c2c5838 | [Independent client](../../scripts/verify_mcp_exports.mjs) | PASS |
| Unsafe saves | No unintended output | Decline, expiry, stale source, competing file and changed staging refused | python -m pytest -k mcp --no-cov | c2c5838 | [Permission cases](../../tests/unit/test_mcp.py) | PASS |
| Native capability | Advertise only installed readers | Base, inventory and solid installations matched on both clients | Installed wheel from source archive | 9a083df | [Installation checks](../../.github/workflows/ifc-example.yml) | PASS |
| IFC identity and exclusions | Reproduce four CLI reports | One violation, zero after raising the duct, missing body excluded, plant containment 0.08 m³ | ifc-clashes and BCF manifest comparison | 9a083df | [IFC fixtures](../../tests/unit/test_ifc_mcp.py) | PASS |
| Cancellation | Stop nested reader and reuse session | Linux worker and reader exited, next inventory returned one element | Stdio cancellation during native processing | 9a083df | [Worker lifetime](../../src/cad_dxf_agent/cli/mcp_server.py) | PASS |
| Commercial host acceptance | A person inspects a real client form | Only SDK fixture hosts exercised | External client evaluation | c2c5838 | [Host requirements](../../README.md#save-one-reviewed-file-from-an-mcp-host) | NOT RUN |

## Recovery and next decision

Restart without the save destination, IFC inputs and alignment grant. The installed
solid-enabled server then ran the read-only office check. It returned handles 43
and 44 and refused a client output argument. Existing drawings stayed unchanged.
Keep the CLI available if the client cannot present an independent decision.

The release owner should verify the intended host and platform before including
the opt-in write workflow in cad-dxf-agent-l83. Keep real reviewer timing and
accuracy claims open until independent fixtures and metrics in cad-dxf-agent-7y4.4
are available.

## Efficiency and closeout

The local observation interval spanned 68 minutes. The 22 export and reader tests
took 65 seconds. Four optional geometry tests skipped on the base installation
ran in the solid profile, where five IFC tests took 120 seconds. The candidate
wheel was 693,065 bytes and the source archive 626,902 bytes. An initial image
build lacked JPEG headers. Supplying local development headers restored the
pinned build and its PNG, JPEG and ImageMath checks. An interrupted export test
and an interrupted Node trial were repeated to completion. The cancellation
trial was deliberate. The first Windows run on Python 3.11 and 3.12 reported
a failed reader probe on a base installation. The drawing dependency expands
the home path on import. The follow-up assigns the worker a private Windows
profile and application directories. Both probes then passed. Windows 3.11
completed the matrix, while 3.12 rejected four model pairs during startup.
On Windows the path and file handle can report different meanings for ctime.
The follow-up compares creation times across open and checks the handle's
change time across the read. Track the rerun in cad-dxf-agent-0oj.
The [PR checks](https://github.com/jeremylongshore/cad-ai-agent/pull/454/checks)
record remote attempts separately. Aggregate runner seconds, cache hits,
agent usage attributable to this epic and billed cost are unknown.

[Documentation index](../000-INDEX.md)
