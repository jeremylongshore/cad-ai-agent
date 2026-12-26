# Issuing a revised DXF with its external drawings

## Owner report

A drafter can now change a line, check the redrawn dimension and approve a revision
row on a sheet that depends on other DXFs. The recipient gets a complete drawing
set. If a supplier replaces a referenced drawing between review and issue, the
old approval expires even when the host file is identical.

In the [worked example](../../tests/fixtures/revision/README.md#issue-a-referenced-sheet),
the model gained 75 mm and every paper layout kept its original total. No field
time savings were measured. Keep the original set and use the issued copy for
review until an independent designer has checked the quantities and sheet.

| Record | Evidence |
| --- | --- |
| Scope | 2D integration closeout by Codex, CAD template 1.0.0, 25–26 December 2026 UTC. The repository operator holds the private logs and traces. |
| Acceptance | Resolve all reachable drawings, redraw the linked measurement and issue one approved row. Beads `cad-dxf-agent-6lb`, `cad-dxf-agent-loo` and `cad-dxf-agent-502`. Report `cad-dxf-agent-bnf.25` under `cad-dxf-agent-bnf`. |
| Revisions | Base `3066814`, drawing-set trial [#441](https://github.com/jeremylongshore/cad-ai-agent/pull/441) at `f6aa8ad`, integrated [#444](https://github.com/jeremylongshore/cad-ai-agent/pull/444) at `8aed1cd`, merged as [`9e28999`](https://github.com/jeremylongshore/cad-ai-agent/commit/9e28999178eb077997677f5e70b1d8e57e4d859d) with the same tree. |
| Review | Report awaiting review. Independent drawing check pending under `cad-dxf-agent-1kw.12`. No release or deployment was performed. |

## What changed and why

A bare host could omit three external drawings. The issue command now checks
the host and its dependencies against the preview. An unresolved file or an
attachment loop blocks issue. Repeated placements of the same file still count
separately. A direct overlay travels with the host. A nested overlay stays out.

The editor rebuilds supported associated dimensions. Ambiguous associations
and incompatible styles require review. The sheet workflow previews a specific
blank row in a mapped title block or text grid. A revision note alone cannot
authorize that change.

## Verification evidence

| Criterion | Expected | Observed | Command and environment | Tested SHA | Evidence link | Result |
| --- | --- | --- | --- | --- | --- | --- |
| Missing file or circular link | Block incomplete issue, preserve other layouts | Both affected placements flagged. Repair required a new preview. The host stayed unchanged. | Python 3.12, pytest on issue sets, revision packets and xref delivery | `8aed1cd` | [Issue tests](../../tests/unit/test_issue_set.py) | PASS |
| Replaced child | Refuse the stale approval | Same host and different rail blocked issue | Same pytest run | `8aed1cd` | [Replacement test](../../tests/unit/test_issue_set.py#L101) | PASS |
| Native measurement | Line 84 changes from 75 to 150 mm | Dimension 8B measured 150 and its graphics printed 150 | Chromium, seeded workstation | `8aed1cd` | [Browser replay](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/51912677406/job/160501343586) | PASS |
| Sheet and dependencies | Write C to A-102 row 3 once | Row B survived, all three child DXFs matched byte for byte and retry returned the same ZIP | Chromium, seeded workstation | `8aed1cd` | [Readback assertions](../../web/frontend/e2e/revision-tables.spec.js#L195) | PASS |
| Length reconciliation | +75 mm in Model, zero change in paper space | Independent calculation from vertices, bulges and insertions agreed on both trial sets. Prior rows and locks survived. | Local native readback against four CSVs | `f6aa8ad` | [Trial scope](https://github.com/jeremylongshore/cad-ai-agent/pull/441) | PASS |
| Independent designer review | Trace each CSV and delivered field to the set | Still awaiting a second person | Manual | Pending | `cad-dxf-agent-1kw.12` | BLOCKED |

To repeat the local checks, run the following from the repository root.

```sh
python -m pytest tests/unit/test_issue_set.py tests/unit/test_revision_issue_packet.py tests/unit/test_xref_delivery.py --no-cov
cd web/frontend
TARGET=workstation npx playwright test revision-tables.spec.js --grep 'issue a referenced set'
```

The browser test needs the running [workstation](../../README.md#run-the-browser-app-locally).
The CLI example stamps the sheet without scaling the line. Use the browser test
for the measurement change.

## Failures, recovery and next review

The first browser trial returned HTTP 503 because final hashing used a ZIP
member stream in place of the file path. Separating the two restored delivery.
The [retry and recipient checks](../../web/frontend/e2e/revision-tables.spec.js#L239)
cover the returned bytes. An external reader showed the new measurement but
superimposed paper layouts. The team checked the row by layout and native handles.

If verification fails, withhold the issued ZIP. Reopen the untouched source set,
restore any missing references, and repeat preview and approval. The repair tests
exercise this recovery. A deployment rollback was unnecessary because the trial
ran on copies. Retain both archives until the designer reconciles the quantities.
The repository owner coordinates that review before closing `cad-dxf-agent-1kw.12`.

## Efficiency and closeout

The 16 focused tests took 11.27 seconds. The [final PR checks](https://github.com/jeremylongshore/cad-ai-agent/pull/444/checks)
ran 24 successful Actions jobs on their first attempts, totaling 2,403 job
seconds across 498 seconds of wall time. The main-only benchmark was skipped
on the PR. Updating the earlier candidate canceled its CI run. The two final
Python runs each reported 6,004 passes, 59 skips and 41 expected failures.
All 57 workstation tests passed. The 155,538,636-byte evidence artifact contained
57 readable browser traces.
The checks reused the earlier native arithmetic separately from the integrated
browser run. No external model calls were needed. Agent usage, billed cost,
cache savings, peak memory and storage costs are unknown. The private companion
contains the raw logs, traces and native readbacks.

[Documentation index](../000-INDEX.md)
