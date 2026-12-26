# CAD after-action report template

CAD edition 1.0.0 adapts the Catalyst developer workflow §10 and report template v1.0.0.
Use the full report for planning approval, phase close, an incident or a significant failure.
Use the routine report for an epic that ends without an incident. A PR can supply evidence
for a report. Filing the template does not close a milestone.

Run `python scripts/check_docs_index.py` from the repository root. Check other open PRs
for number conflicts. Copy the sections below into `000-docs/000-aars/NNN-AA-AACR-short-name.md`.
Replace NNN with the next global number. Keep one report format and both shared sections.
Add the folder-relative link to the category table and the same number to the timeline in
[the index](000-INDEX.md). In a nested report, link back with `../000-INDEX.md`.
Run the validator again before submission.

## Owner report

Name the milestone and the operator who benefits. Describe the task they can now perform,
the observed change in time or errors, and what failed or remains untested. Distinguish
the tested candidate, merged revision, released installer and verified deployment. Give a
recommendation and the exact decision needed for each unresolved question.

| Record | Value to supply |
| --- | --- |
| Scope | Report format, author, UTC interval, template version and evidence custodian |
| Acceptance | Measurable target, Bead, parent epic and PR link |
| Revisions | Starting and tested commits, merged SHA and release tag where applicable |
| Review | Awaiting review, partial, blocked or complete, with dated evidence |

## Routine epic

- **What** changed in the drawing workflow and how many cases were affected?
- **Why** was this solution chosen and what alternative was considered?
- **Verification** uses the evidence table below, including a negative control.
- **Rollback** gives the recovery steps and the observed result or reason for omitting the drill.
- **Next** identifies the responsible decision maker and the Beads that carry residual work.

## Full report

1. **Outcome and value.** Compare measured results with the original workflow.
2. **Scope.** Identify what shipped, what was deferred and any omitted documentation.
3. **Design.** Describe alternatives, interface changes, compatibility and drawing invariants.
4. **Verification.** Complete the evidence table for every acceptance criterion.
5. **Failures.** Connect each finding to a confirmed or provisional cause, remediation,
   retest evidence and remaining risk.
6. **Lessons.** Link the regression, standing instruction or check that prevents recurrence.
7. **Operations.** Explain time, cost, memory, storage, support and effects on acceptable
   data loss and recovery time.
8. **Rollback.** Give the procedure, restore evidence and prior reader compatibility.
   Explain any recovery step that could not be exercised.
9. **Follow-up.** Link the Beads in dependency order with owners for open decisions.

## Verification evidence

Report PASS, FAIL, SKIPPED, NOT RUN and BLOCKED separately. Include a case expected to
fail safely. For edits, reopen the delivered drawing and compare approved handles,
protected geometry and the unchanged source. Identify any converter or model stand-in.

| Criterion | Expected | Observed | Command and environment | Tested SHA | Evidence link | Result |
| --- | --- | --- | --- | --- | --- | --- |
| Replace with a single acceptance check | Include units | Include units | Include fixture version | Commit | Sanitized result | Status |

## Efficiency and closeout

List affected contracts, risk, selected checks, omissions with reasons and evidence reused
at the same SHA. Record local duration, wall time, linked CI job seconds, cancellations,
cache hits and attempts, artifact size, agent usage and billed cost. Mark unavailable
measurements unknown. Link the next improvement to its Bead.

Keep client drawings, names, private paths, credentials and raw traces in restricted
storage. Mention the private companion if one exists. Follow the repository handoff
instructions with the public report URL. Record submission, merge and acceptance
separately as dated Bead comments. Keep the submitted report awaiting review until a
reviewer records the outcome.
