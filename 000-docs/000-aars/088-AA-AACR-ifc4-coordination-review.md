# Reopening an IFC4 clash review in a second viewer

## Owner report

A coordinator can now check two IFC4 models, find the original objects, record
an exception and send a measured issue to another viewer. In the bundled
structural and mechanical example the beam and duct share 0.016 m³. Accepting
that exception leaves one measured violation. The recipient can reproduce
the decision history from the JSON and both original files.

Use the [workstation walkthrough](../../README.md#review-ifc4-models-in-the-workstation)
for the first check. Keep the original IFC files, the review JSON and the BCF
together. BCF carries the issue and viewpoint. The JSON carries the full review.

| Record | Evidence |
| --- | --- |
| Scope | Routine epic report, template 1.0.0. Codex tested the final workflow on 26 December 2026, 08:08–08:48 UTC. The operator holds the private logs and traces. |
| Acceptance | cad-dxf-agent-f29 and f29.6. Reproduce both object selections, scope, transform, measurements and decisions. [Implementation PR 447](https://github.com/jeremylongshore/cad-ai-agent/pull/447) |
| Revisions | Base b37c7fd. Tested application e23f661 and final test configuration 70fec2d. Merged as 1c25409. No release or hosted deployment was tested. |
| Review | Submitted for review. Independent field use and time savings remain unmeasured. |

## What changed and why

An issue can be geometrically correct and still select the wrong object in
another viewer. The two plant fixtures reuse GlobalIds across files. The
[review reader](../../src/cad_dxf_agent/bim/review.py) identifies a source by
its model hash and GlobalId. The BCF selection uses the GlobalId alone, so
the exporter refuses this ambiguous pair. The corrected handoff example
uses a beam and duct with distinct IDs (cad-dxf-agent-f29.7).

The CLI and browser were tested with the repository's synthetic Apache-2.0
fixtures. All measurements used IfcOpenShell 0.9.0.post1 and Open CASCADE
bindings 7.9.3.1.1. No customer models or model-provider calls were used.

## Verification evidence

| Criterion | Expected | Observed | Command and environment | Tested SHA | Evidence | Result |
| --- | --- | --- | --- | --- | --- | --- |
| Installation | Optional backend works outside the checkout | Base CLI refused the check without writing output. The extra passed 81 installed tests. | Linux, Python 3.12, wheel built from the source archive | e23f661 | [IFC workflow](../../.github/workflows/ifc-example.yml) | PASS |
| Source selection | Select B1 and D1 and look at their measured witness | That Open Components 3.6.1 with web-ifc 0.0.77 selected both original GlobalIds. The camera ray passed within 1 µm of (2.1, 0.8, 2.7) m. | Load both originals and the browser BCF in Chromium, then run ifc-clashes --verify-bcf | e23f661 | [Original models](../../src/cad_dxf_agent/bim/examples) | PASS |
| Decisions | One penetration after acceptance | Edited history returned HTTP 422. The original review reopened with one accepted pair and the office DXF still active. | Compose with BIM, Chromium and installed ifc-review | e23f661, 70fec2d | [Browser cases](../../web/frontend/bim-e2e/ifc-coordination.spec.js) | PASS |
| Units and identity | Recover the rigid transform and block ambiguous selection | The metre and millimetre pair retained 0.08 m³ of containment. BCF export returned HTTP 422. | Browser class filters and installed replay | e23f661, 70fec2d | [Plant fixtures](../../tests/fixtures/ifc) | PASS |
| Incomplete coverage | Withhold a total when a feature is excluded | The sleeved beam retained one exclusion, a null count and no BCF download. | All classes, browser and installed replay | e23f661, 70fec2d | [Opening fixture](../../tests/fixtures/ifc/sleeved-beam.ifc) | PASS |

## Failures, recovery and next review

The native wheel needed libGL at import. The optional image now checks that
import as its runtime user. A private checkout also left the Caddy configuration
unreadable to the non-root browser. Giving the image copy to that user restored
startup without changing the checkout (cad-dxf-agent-a3w). A browser test caught
lost focus when the dialog closed. Closing the native dialog before unmounting
restored focus to its launcher.

The first CI scan rejected a conditional skip. Separate Playwright configurations
now require the full native workflow and the base workstation's setup guidance.
The audit rules stayed unchanged.

For rollback, rebuild the same project with
`docker compose -f compose.yaml up -d --build --wait` and preserve the
library volume. In the drill, the standard API returned 503 with setup
instructions, the downloaded office DXF matched the original byte for byte
and the library stayed empty. The [base setup test](../../web/frontend/e2e/ifc-setup.spec.js)
and four office and offline cases passed. Rebuild with both Compose files to
read the saved IFC review again. The base CLI cannot verify it without the
optional backend.

The operator should keep IFC checks optional. Before relying on a project model,
the coordinator must verify alignment, eligible classes and exclusions. A checksum
detects accidental changes. It cannot establish who entered a decision. The epic
covers file interoperability. Performance on large federated projects remains
untested.

## Efficiency and closeout

Linux replay with the installed CLI reproduced all three browser JSON files
byte for byte. GNU time reported 13.64 s and 332,896 KiB maximum RSS for the
beam and duct, 10.07 s and 331,892 KiB for the plant pair, and 9.00 s and
331,356 KiB for the incomplete case. These are single runs on a shared host.
The memory readings do not sum concurrent processes. The 85 native IFC and BCF
tests took 184 seconds. The initial successful pair of browser tests took
2.3 minutes and produced 8.3 MiB of local results.

The final local browser run took 2.7 minutes and repeated all three JSON
downloads byte for byte. The closeout interval was 40 minutes. Across two PR
revisions the GitHub Actions jobs consumed 2,260 and 2,648 summed job seconds.
The [first CI run](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/51922468067)
had three cancelled jobs and failed the audit and its summary. The
[final CI run](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/51922915967),
[native workflow](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/51922915942)
and [standard workstation](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/51922916017)
passed. The benchmark runs on main and was skipped on the PR.
Agent usage for this module, cache hits and billed cost are unknown.
Raw reports, logs, screenshots and traces remain with the operator.

[Document index](../000-INDEX.md)
