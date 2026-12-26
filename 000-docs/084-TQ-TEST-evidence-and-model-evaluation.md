# Evidence and model evaluation

**Proposed qualification protocol for R1–R7.** Start from the
[requirements](081-PP-PROD-cad-coordination-requirements.md) and the acceptance
criteria in Beads. A test result applies only to the recorded revision, inputs and
environment. A checkout, an installed artifact and a running deployment need separate evidence.

## Establish the ground truth

Run `python scripts/check_revision_corpus.py --smoke` for public regression inputs.
The baseline inventory reports zero independent benchmark pairs. Keep demonstrations
and development fixtures separate from the blind set. Use the
[corpus checker](../scripts/check_revision_corpus.py) with a rights-cleared private
manifest and its previously frozen digest for a benchmark. Record provider permissions
separately from local processing rights.

Split by project before tuning. Keep revisions, related sheets and reused templates
together. Record original hashes, permitted use, units, independently labeled source
objects and tolerances. Resolve disagreements with a second reviewer before scoring.
Reject leakage, repeated reviewer evidence, ambiguous rights and unfrozen changes.
Report actual eligible denominators and exclusions for each format.

## Freeze measurement definitions

Use the [joint intake procedure](../tests/fixtures/revision/README.md#freeze-ifc-scan-and-edit-inputs)
to pin the revision manifest, IFC pairs, scan pages and edit tasks together.
The checker reports coverage, exclusions and the measurement definitions
bound to that freeze. Rerun it with the original digest before scoring.
An empty denominator gives an undefined ratio. Keep failure counts,
sample sizes and missing observations alongside timing results.

## Reproduce a result

| Claim | Positive control | Failure control and evidence |
| --- | --- | --- |
| R1 and R2 | Two models, surveyed transform, known penetration and an independent viewer. Compare both client results with the CLI. | Swap order and units. Include touch, box overlap, missing geometry, rejected workspace, expired grant and retry. Report pair precision, recall and unsupported fraction. |
| R3 | Reuse a nested child twice, edit the host, verify dimensions and approve one row. Reopen after moving the set. | Substitute a missing and a circular child. Check incomplete scope, no false totals and intact originals. Retry after repair with new approval. |
| R4 | Reconcile one workbook formula, cached amount and editable memo item to the signed delta and price book. | Remove a rate, switch currency, supply formula-like text and alter an archive member. Preserve unpriced rows and refuse invalid packets. |
| R5 | Compare identified faces, connected paths, numerator and denominator with a hand calculation. | Separate levels and projected versus spatial length. Remove a required rule input and check that the result requires review. |
| R6 | Randomize manual and assisted order on paired held-out sheets. Time corrections through verified export. | Keep skew, mixed scales, conflicting landmarks and failed attempts. Report false accepts, manual recovery, sample sizes and uncertainty. |
| R7 | Score the intended operation, exact targets and delivered geometry independently. | Include refusals, duplicate labels, locked targets and stale approvals. Require unchanged unrelated geometry and original bytes. |

Save the seed, exact commands, OS, installed versions, timestamps, input and output
hashes, operator decisions, sanitized results and exit codes. Keep raw logs,
screenshots, browser traces and error reproductions private. Record the failed attempt,
cause, remediation and retest at its own SHA. Report skipped, blocked and unmeasured
cases explicitly. Verify a clean wheel outside the tree and reopen an exported packet
in a fresh client. Use the [revision fixtures](../tests/fixtures/revision/README.md)
for regression and the [CI contract](../tests/TESTING.md) for gate selection.

## Review manual scan registrations

Follow the [manual trial procedure](../tests/fixtures/revision/README.md#measure-manual-scan-review).
Check every attempted fit, including retries and corrections. Compare native
corners with independent answers even when held-out fit error is zero. Preserve
the full project denominator. Only use reviewed blind observations for the baseline.

## Compare model-assisted edits

Use the [native edit rubric](../tests/fixtures/revision/README.md#score-a-native-edit-run)
for recorded observations. Preserve the independent reference DXF outside
the planner workspace and check the private receipt against the original run.

Start with mock, deterministic and authorized recorded responses. Measure routing
accuracy, refusal behavior, proposal correctness and reopened geometry separately.
A classified prompt alone supplies no edit score. Freeze prompts, context limits,
allowed tools, tolerances and retry rules. Record model snapshot, request identifiers,
attempts, input, cached and output usage, latency, reviewer time and failure severity.
Apply dated rates once per billable category. Treat missing counters as unknown.

Use the [offline attempt ledger](../tests/fixtures/revision/README.md#estimate-the-cost-of-an-edit-run)
to reconcile reported tokens against the dated rate table. Keep estimates
distinct from invoiced charges. Test the exact budget boundary and an
unpriced request before using the result in a comparison.

Only run live trials after approval of the data, provider and spend ceiling. Reserve
the worst permitted next call including retries against the remaining budget and
stop if it cannot be bounded. Randomize provider order with three trials per eligible
task. Publish total cost divided by verified correct edits, correct edits per dollar
and paired uncertainty. Report undefined ratios when denominators are zero. Any
unauthorized edit fails the safety criterion. Retain the baseline on inconclusive
results and keep the previous configuration available for rollback.
