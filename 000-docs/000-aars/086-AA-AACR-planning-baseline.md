# CAD coordination planning review

## Owner report

The owner approved the seven outcomes and their acceptance criteria on 25 December
2026. A reviewer can now trace each proposed release to its evidence requirements.
For example, two placements of one external drawing must count twice, while a
reference back to an ancestor must stop with an incomplete result. The drafter
will still need to verify the delivered geometry in a second reader.

The review covered 55 tasks and 95 blocking links. The public fixture inventory
contained zero independently labeled benchmark pairs. The security audit failed on
Pillow 13.0.0. Keep integration on hold pending a supported fix. Begin with the
optional two-model IFC4 experiment. Defer viewer and SDK selection until the
compatibility trials provide evidence. No new CAD capability shipped at this milestone.

| Record | Evidence |
| --- | --- |
| Scope | Full planning report, CAD template 1.0.0. Codex prepared the report. The repository operator retains the private evidence. |
| Period | 25 Dec 2026 UTC, 05:05 through owner review at approximately 08:21 |
| Acceptance | Trace all seven outcomes to live Beads, source evidence, rollout and recovery. `cad-dxf-agent-bnf.3` under `cad-dxf-agent-bnf`. |
| Revisions | [Base b9c817d](https://github.com/jeremylongshore/cad-ai-agent/commit/b9c817ddc615f732e0d602fefa947b61bd7b1635) through [reviewed fec468a](https://github.com/jeremylongshore/cad-ai-agent/commit/fec468a5d2db7edd88c1a79bb8c6adcb28b9cc4c) in [PR #416](https://github.com/jeremylongshore/cad-ai-agent/pull/416). |
| Review | Owner approved the plan in session, recorded on the Bead. This report awaits review. Integration is blocked. No merged SHA, release tag or deployment applies. |

## 1. Outcome and value

The [requirements](../081-PP-PROD-cad-coordination-requirements.md) define
what a coordinator, estimator or reviewer must be able to reproduce. They separate
an accurate drawing edit from a correct interpretation of a prompt. Operator time
savings remain unmeasured.

## 2. Scope

The five planning documents, report template, linked inventory and validator are
in the reviewed branch. The [release map](../085-PP-PLAN-incremental-release-plan.md)
retains the three existing drawing delivery checks alongside the 52 program tasks.
The implementation epics still own the proposed features. No required planning
document was deferred.

## 3. Architecture and tradeoffs

The [architecture](../082-AT-ARCH-cad-coordination-blueprint.md) keeps geometry
and approval checks in Python. The [boundary decision](../083-AT-ADEC-bim-and-agent-boundaries.md)
calls for a read-only optional IFC reader to preserve solid and placement evidence.
A projection alone cannot establish penetration. Two clients must reproduce the same
results before exposing agent tools. Existing native packets retain their readers.

## 4. Verification

These results refer to the reviewed planning content at `fec468a`. Local checks ran
on Linux with Python 3.12. The private companion contains raw logs and tracker extracts.

| Criterion and command | Expected and observed | Result |
| --- | --- | --- |
| [Requirement map](../085-PP-PLAN-incremental-release-plan.md) against `bd show` and `bd dep cycles` | All seven outcomes covered. Both endpoints present for 95 blocking relationships. No blocking cycles. | PASS |
| [Index](../000-INDEX.md) via `python scripts/check_docs_index.py` | 77 numbered files and 79 links before this report. Both historical 055 paths preserved. | PASS |
| [Negative controls](../../tests/unit/test_docs_index.py) via `python -m pytest tests/unit/test_docs_index.py tests/unit/test_validators.py` | 21 passed, including rejection of new duplicates and a broken link. | PASS |
| [CI](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/51736027688) and [wheel installs](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/51736027764) | Both Python test jobs and both installed examples passed. | PASS |
| [Security](https://github.com/jeremylongshore/cad-ai-agent/actions/runs/51736027763) via pip-audit | Expected a clean audit. Pillow 13.0.0 reported CVE-2026-137940. | FAIL |
| Main-only benchmark | The reviewed event was a pull request. | SKIPPED |
| [Independent qualification](../084-TQ-TEST-evidence-and-model-evaluation.md) via `python scripts/check_revision_corpus.py --smoke` | Zero independent pairs available in the public inventory. No field or paid trial. | NOT RUN |
| Integration and release | Await resolution of the security gate. | BLOCKED |

## 5. Failures and causes

The flat inventory omitted diagram 079 from the timeline. The validator now compares
the two tables with the files recursively. The broad tracker diagnostic timed out
while traversing every link type. A separate topological check agreed with direct
cycle detection. Keep reciprocal review links and track the diagnostic in `bnf.10`.
The unresolved [Pillow advisory](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)
remains under `bnf.4`. No exception was added.

## 6. Lessons

A repeated reference and a recursive reference need different tests. The
[agent guide](../../AGENTS.md#start-here) records this distinction. Require both
before issuing a drawing set.

## 7. Operational impact and efficiency

The reviewed CI workflow took 378 elapsed seconds and 743 successful job-seconds.
Those measurements exclude the separate wheel and security workflows. Timing
comparisons belong to `bnf.12`. Local compute time, cancellations, cache hits,
artifact size, agent cost and memory were not measured for this milestone.
The index check adds a repository scan. The plan changes no drawing storage,
backup schedule or restore procedure, so recovery objectives remain unchanged.

## 8. Rollback

Before merge, retain the base checkout for production use. If the documentation
needs correction after integration, revert the documentation change through review,
restore the prior index and verify historical links. No data migration or runtime
rollback drill applies to a planning change.

## 9. Follow-up

The BIM engineer owns backend feasibility under `f29.1`. Shared contract and
corpus work start under `7y4.1` and `7y4.4`. The release lead retains the audit
hold. Record report review, merge and eventual release independently on the Beads.
