# Which drawing cases can count toward an independent trial?

## Owner report

**Zero independent revision pairs qualified.** The intake held 36 pairs
across four projects. All lacked two independent observations and a reconciled
answer. The checker withheld publication on both runs. The 18 native DXF
pairs and 18 vector PDF pairs remain available for curation. Of the submitted
pairs, 24 belong to tuning projects and 12 to blind projects. None currently
counts toward a performance claim.

A reviewer can now check IFC pairs, scan pages and edit requests against
that same project split before tuning. No independent cases in those three
families were supplied. Curators should keep the blind assignments intact
and obtain independent reviews before comparing results.

| Record | Evidence |
| --- | --- |
| Scope | Routine epic report, template 1.0.0. Codex, 26 December 2026, 13:03–13:14 UTC. The operator holds the restricted evidence. |
| Acceptance | cad-dxf-agent-7y4 and 7y4.4. Require reproducible source identity and refusals, a separate count for each case family and verified evidence before scoring. |
| Revisions | Base 19bfec2. [Intake change](https://github.com/jeremylongshore/cad-ai-agent/pull/457) tested at e33202d. The report accompanies the change for review. No release or deployment. |
| Review | Awaiting review. Independent labeling and performance evaluation remain open. |

## What changed and why

The [source contracts](https://github.com/jeremylongshore/cad-ai-agent/pull/420),
[shared review operations](https://github.com/jeremylongshore/cad-ai-agent/pull/426)
and [packet checks](https://github.com/jeremylongshore/cad-ai-agent/pull/424)
preserve the original drawing identity across clients. Trial inputs need
the same care. Two different filenames can contain one observation.
A template can also carry information from a tuning project into a blind one.

The [joint checker](../../scripts/check_evaluation_corpus.py) compares actual
bytes even when the recorded digest is wrong. It excludes both sides of a
split conflict before counting cases. The supplement pins a separate
revision manifest and measurement definitions. The revision scorer keeps
its original input format. A curator still has to establish the rights,
independence, related projects and correctness of the labels.

## Verification evidence

| Criterion | Expected | Observed | Command and environment | Revision | Evidence | Result |
| --- | --- | --- | --- | --- | --- | --- |
| Source identity and refusals | CLI and shared operations agree | Source locators, measured rows, sheet refusals, review limits and packet replays passed | Python 3.12, pytest | e33202d | [Operations](../../tests/unit/test_review_operations.py) and [packets](../../tests/unit/test_packet_manifest.py) | PASS |
| Complete synthetic intake | Meet 30 pairs, six projects, ten blind pairs and three extra families | The generated set froze and reopened. No field data was counted | pytest, development checkout | e33202d | [Intake tests](../../tests/eval/test_evaluation_corpus.py) | PASS |
| Negative controls | Block copied reviews, stale pins, missing permission, public inputs and split leaks | Excluded affected rows and prevented publication. A changed protocol or outer pin failed verification | pytest and separate CLI processes | e33202d | [Procedure](../../tests/fixtures/revision/README.md#freeze-ifc-scan-and-edit-inputs) | PASS |
| Historical scoring | Reproduce five timed reports | Five byte matches. Reordered jobs retained the scripted −5 s median. Wrong units and missing observations reduced the correct-job count | python -m scripts.score_revision_run | e33202d | [Scoring tests](../../tests/eval/test_revision_scoring.py) | PASS |
| Actual intake | Withhold unreviewed inputs | Two matching reports, 36 findings, zero eligible pairs and no new frozen file | python -m scripts.check_evaluation_corpus | e33202d | [Protocol](../084-TQ-TEST-evidence-and-model-evaluation.md) | PASS |
| Field accuracy and timing | Independent reference and observations | No qualifying sample. Accuracy and time savings remain unknown | Independent trial | e33202d | [Requirements](../081-PP-PROD-cad-coordination-requirements.md) | NOT RUN |

## Recovery and next decision

The first historical replay selected the complete candidate for the omitted
rail. Comparing the archived input digests identified the correct submission.
Repeating all five comparisons restored exact output parity. The separate
CLI drill preserved the frozen bytes after an overwrite attempt. Replacing
the second scan observation with the first excluded that scan and left
the IFC and edit cases eligible.

Retain the earlier manifest, observations and scorer output. If a new
supplement fails, stop that comparison, recheck the earlier revision input
against its recorded digest and preserve the finding. Resolve missing
permissions or observations before issuing another freeze. Keep private
paths, prompts, reviewer details and input digests out of public reports.

The curator owns collection and reconciliation in cad-dxf-agent-ow0.1.
The remaining eligibility gaps are 30 pairs, six projects and ten blind
pairs. The scan baseline (jz6.1) and edit rubric (tzq.1) can use the new
intake. Their operators must record real denominators before reporting results.

## Efficiency and closeout

The local interval was about 11 minutes. The focused run passed 101 checks
in 18.76 seconds, including 21 new evaluation tests. The selected takeoff,
redline, sheet and corpus run passed 455 checks in 73.95 seconds. One shell
ended after the quality checks and before the focused run. The separate
focused run completed. The operator retains the logs, private reports and
replay comparisons. [PR checks](https://github.com/jeremylongshore/cad-ai-agent/pull/457/checks) record remote results.
Final runner seconds, cache hits, agent usage and billed cost were unknown
at submission. No package build was required for the local script trial.
No model requests or customer uploads were made.

[Document index](../000-INDEX.md)
