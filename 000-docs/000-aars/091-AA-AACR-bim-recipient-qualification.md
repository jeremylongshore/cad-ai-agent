# Checking an IFC review and its BCF delivery together

## Owner report

**The tested source workflow passed. Hold public distribution.** A coordination
lead can now give a recipient two original IFC files, the review JSON and the
issued BCF. One command checks the geometry, history and issue file together.
The recipient no longer has to transcribe the transform, confirmation ID, class
filters or clearance settings. The trial measured reproducibility. It did not
measure field productivity.

| Record | Evidence |
| --- | --- |
| Scope | Full qualification report, CAD template 1.0.0. Codex, 26 December 2026, 12:23–12:38 UTC. The operator retains the private evidence. |
| Acceptance | cad-dxf-agent-cyp.2 under cad-dxf-agent-cyp, with cad-dxf-agent-1w5. Reproduce the original review, selections and client results, refuse mismatches and recover the 2D workflow. |
| Revisions | Base d068470. [PR 455](https://github.com/jeremylongshore/cad-ai-agent/pull/455) tested at 0720ddb and merged at d133912. No new tag, released installer or hosted deployment. |
| Review | Submitted for review. Independent field acceptance remains open. |

## Decision and scope

The [published v1.0.0](https://github.com/jeremylongshore/cad-ai-agent/releases/tag/v1.0.0)
points to f2b9cf3. The candidate also reports 1.0.0 and contains newer code.
Keep the locally built artifacts private. The release owner should select a
distinct version, repeat the qualification on its exact revision and review
distribution notices before publication. Leave the previous installer available.

These checks used the repository's synthetic fixtures. They cover original
deliveries, the local workstation and installed tools. No commercial host,
customer model, marketplace install or provider-backed planning was exercised.

## Design and recipient procedure

The previous path required separately recreating the solid check. That made it
easy to change a filter or compare a different policy. With the [solid extra](../../README.md#check-ifc4-solids-and-required-clearance)
installed, keep the input order and run this in a fresh directory.

```bash
cad-analyze ifc-review beam.ifc duct.ifc --resume ifc-review.json \
  --verify-bcf coordination.bcf --output verified.json
```

[Replay](../../src/cad_dxf_agent/bim/review.py) reconstructs the measurement
from the saved settings and checks the recorded history. The [BCF verifier](../../src/cad_dxf_agent/bim/bcf.py)
then reproduces the issue files from that same measurement before the command
publishes JSON. Accepted issues retain their measured result. The checksum
cannot establish who entered a decision. Keep any viewer edits in a separate copy.

## Verification evidence

| Criterion | Expected | Observed | Command and environment | Revision | Evidence | Result |
| --- | --- | --- | --- | --- | --- | --- |
| Installation | Optional backend on Linux and Windows | Base, inventory and solids passed on Python 3.11 and 3.12 | Wheel from sdist, verify_dist.py | 0720ddb | [Matrix](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/51947719218) | PASS |
| Inventory and placement | Two elements per plant and one B1/D1 candidate | Origins and transformed bounds within 3 × 10⁻⁹ m of web-ifc 0.0.77 | ifc-inventory, ifc-federate, Node 22 | 0720ddb | [Models](../../tests/fixtures/ifc) | PASS |
| Measurement and review | One penetration survives acceptance | 0.016 m³ and one accepted exception. All three browser JSON files reproduced byte for byte | Compose, Chromium, installed CLI | 0720ddb | [Browser cases](../../web/frontend/bim-e2e/ifc-coordination.spec.js) | PASS |
| Viewer | Select both original objects and frame the measured intersection | That Open Components 3.6.1 loaded the issued topic and viewpoint, selected both GlobalIds and aimed within 1 µm of (2.1, 0.8, 2.7) m | Independent Chromium viewer with web-ifc | 0720ddb | [Beam and duct](../../src/cad_dxf_agent/bim/examples) | PASS |
| Refusals | No silent substitutions or overwrites | Changed selection, altered note, wrong duct, different policy and existing destination refused. Accepted a 25 mm clearance policy with two decisions | ifc-review, installed Linux wheel | 0720ddb | [Regression](../../tests/unit/test_ifc_review.py) | PASS |
| Incomplete or ambiguous input | Withhold unsupported output | Duplicate IDs retained 0.08 m³ containment without BCF. One excluded sleeve feature left the count unset | CLI and browser | 0720ddb | [Coverage](../../tests/unit/test_ifc_solids.py) | PASS |
| Two MCP clients | Match CLI and BCF topic map | Python SDK 1.30.0 and TypeScript SDK 1.32.3 agreed on clash, cleared duct, missing body and plant | Installed stdio server and two SDK hosts | 0720ddb | [Fixtures](../../tests/unit/test_ifc_mcp.py) | PASS |
| Earlier deliveries | Reopen a prior IFC review and a v13 schedule | Archived review and BCF verified. The 1,431-byte spreadsheet matched the archived CSV | ifc-review and review-takeoff outside checkout | 0720ddb | [Quantity packet](../../tests/fixtures/revision/table_names/sender-v13.zip) | PASS |
| Desktop and plugin | Preserve local drawing review | Installed Qt open, edit, export and recovery passed with the mock planner. Plugin manifest validated and its CLI commands reproduced four rows | Linux offscreen Qt, claude plugin validate, office example | 0720ddb | [Desktop trial](../../scripts/smoke_desktop_drawing.py) | PASS |
| Recovery | Remove native readers and restore saved work | Standard workstation reopened the saved DXF. IFC checks were unavailable and office deltas stayed +20 ft and +1 outlet | Clean package and separate Compose volume | 0720ddb | [Backup](../../README.md#back-up-or-restore-the-docker-library) | PASS |
| Published installer | Exact tag and installation | Candidate shares the old release number. No new installer issued | Release owner qualification | 0720ddb | [Version](../../src/cad_dxf_agent/__init__.py) | HOLD |
| Commercial host and live project | Independent operator acceptance | Scripted SDK clients and synthetic models only | External trial | 0720ddb | [Scope](../../README.md#scope) | NOT RUN |

## Findings and lessons

An initial whole-wheel comparison failed after documentation edits. Comparing
individual members showed 252 identical files. Only the bundled changelog,
package description and file inventory differed. Dependency headers matched.
The rebuilt archives passed the manifest check. The local wheel SHA-256 was
`0cc69262aa94cde66bf11e4bc2adeb720c8493512ea9147a0801da04ae67312c`.
The source archive SHA-256 was
`90ef5af654b23a066f04f29134b2ca2aca6a840727566ee094f631ca5485fe6c`. The withdrawal trial used that
rebuild. Compare both artifact hashes and individual members when repeating
this test. Preserve the tested revision even when version strings match.

A viewer can select the wrong object when two files reuse an ID. Keep both
source hashes in JSON and decline ambiguous BCF issuance. A zero count requires
complete coverage. The [recipient check](../../AGENTS.md#working-on-a-module)
now includes a modified viewpoint as a negative control.

## Operations and rollback

Linux Python 3.12.3 single replays on a shared host used the following resources.
GNU time reports maximum resident size, without summing concurrent processes.

| Browser delivery | Wall time | Peak RSS |
| --- | ---: | ---: |
| Beam and duct with BCF verification | 13.60 s | 327,132 KiB |
| Mixed-unit plant | 15.96 s | 326,768 KiB |
| Incomplete sleeve | 10.63 s | 325,684 KiB |

Each model is limited to 32 MiB. The inventory worker permits 10,000 elements
and 60 seconds. The solid worker permits 2,000 selected elements, 2,000
candidate pairs and 90 seconds. Client timeouts can be shorter. These trials
do not establish performance at the limits. Review [native dependency notices](../../README.md#check-the-bundled-ifc4-beam-and-duct)
before bundling anything. The wheel declares optional dependencies. Installed
metadata identified IfcOpenShell 0.9.0.post1 and the test tool IfcClash 0.9.0
as LGPL-3.0-or-later, and cadquery-ocp-novtk 7.9.3.1.1 and its proxy as
Apache-2.0. That inventory does not settle redistribution of transitive libraries.

Preserve the prior environment and back up the running library before changing
readers. Restore the archive on a separate volume with the standard Compose
file. The 53-second drill included a new primary edit, restoration and two
browser checks using prebuilt images. The original line started at x=0.
The snapshot retained x=12 while the primary advanced to x=17. Recovered
bytes matched the saved edit. The adjacent line and original stayed unchanged.
The snapshot omits later work. Keep the primary online until reconciliation.

The base workstation returned setup guidance for IFC and passed the offline
office test. Removing the optional readers from a disposable environment
preserved the office results. The retained solid-enabled environment reopened
the archived review. No production library was touched.

## Efficiency and closeout

The source archive measured 627,766 bytes and the rebuilt wheel 693,725 bytes.
The 83 installed native tests ran in 127 seconds. Five solid-profile client
tests took 185 seconds. Two browser cases took 2.2 minutes and produced
9.2 MiB of private results. The six [PR workflows](https://github.com/jeremylongshore/cad-ai-agent/pull/455/checks)
ran once each, with 2,877 summed job seconds and no cancellations. The
benchmark runs on main and was skipped on the PR. Both [Python suites](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/51947719248)
reported 6,096 passed, 68 skipped, 41 expected failures and 91.84% coverage.
The separate solid-enabled runs covered optional geometry checks.
The local observation interval was 15 minutes.
Cache hits, agent usage attributable to the candidate and billed cost are unknown.
The operator retains hashes, raw traces, logs, errors, screenshots and backups.

The release owner tracks versioned installation and first-use evidence in
cad-dxf-agent-1vm.1. The reviewer tracks independent fixtures and timing in
cad-dxf-agent-7y4.4. Both remain outside this source qualification. The
[release plan](../085-PP-PLAN-incremental-release-plan.md) separates the
drawing issue candidate and final program decision.

[Document index](../000-INDEX.md)
