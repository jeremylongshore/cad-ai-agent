# Recovering the project tracker after a diagnostic changed its schema

## Owner report

The installed Beads client temporarily lost access to the local project tracker.
I ran a candidate client against the working database with `--readonly`. Its
startup code applied 13 migrations before completing the diagnostic.
I recovered the exact pre-migration commit and verified the shared tracker
stayed on schema 53. No drawing, application code or customer data was part
of the test.

The operator can now check blocking cycles in this checkout in about four
seconds. The original diagnostic timed out. Keep the current tracker version
and test any replacement on a disposable copy with no remotes.

| Record | Evidence |
| --- | --- |
| Scope | Full incident report, template 1.0.0. Codex, 27 December 2026, 01:43–02:03 UTC. The operator holds the restricted logs and recovery copy. |
| Acceptance | cad-dxf-agent-bnf and bnf.10 require two completed checks, a true cycle, a reciprocal review link and preserved issue data. Follow-ups 3v3e and 0zgt cover local storage and this report. |
| Revisions | Base 1c1543c. [Tracker exclusions](https://github.com/jeremylongshore/cad-ai-agent/pull/477) tested at 49993d2. Diagnostic installed locally. Merge pending at submission. No release or deployment. |
| Review | Awaiting review. The maintainer decides whether to adopt a newer tracker after a separate compatibility trial. |

## Failure and recovery

The [original doctor query](https://github.com/gastownhall/beads/blob/v1.1.2/cmd/bd/doctor/integrity.go)
expands paths across every relationship. It timed out on both the project and
a private copy. The direct cycle command considers blocking relationships.
An independent topological sort covered 312 blocking links among 234 nodes.
All 939 durable relationships agreed with the published graph at diagnosis.

Beads 1.2.2 still timed out. Version 1.4.2 reported compatibility errors with
the local server. During the 1.3.0 trial the startup migration log recorded
the change from schema 53 to 66. The installed 1.1.2 client then rejected
that database. The diagnostic flag alone did not isolate the trial.

I checked for other connections and pending writes, stopped the project
server, retained the migrated copy and reconstructed the local database from
the commit immediately before the first migration. I restored the original
remote configuration and restarted the server. The old client could read
the tracker and synchronize again. I checked the schema on the shared
remote after synchronization. No migrated commit was published.

The replacement diagnostic builds Beads 1.1.2 with just the
[upstream cycle fix](https://github.com/gastownhall/beads/commit/88454d54a859653326e4be85c70e2d90616e0e93).
It reads blocking edges in bounded pages. The local Git alias
`git beads-doctor` selects that executable in this checkout. The standard
`bd` remains installed. Other checkouts can use `bd dep cycles --json` and
`bd doctor --check=validate --json` to check dependencies and data integrity.
Keep legitimate two-way review links. A timeout cannot establish a cycle.

## Verification evidence

| Criterion | Expected | Observed | Command and environment | Tested SHA | Evidence link | Result |
| --- | --- | --- | --- | --- | --- | --- |
| Stock broad check | Complete graph check | Invalid connection after 15.17 s locally and 18.58 s in isolation | bd 1.1.2 doctor --agent --json, Dolt 2.1.10 | 1c1543c | [Failure](#failure-and-recovery) | FAIL |
| Candidate opens unchanged schema | 53 | 66 before recovery | bd 1.3.0 --readonly doctor --json | 1c1543c | [Recovery](#failure-and-recovery) | FAIL |
| Recovery | Original commit and contents | 648 issues, 430 comments, 2,025 events, matching ID, dependency, memory and configuration checksums | Dolt history and bd sql, Linux | 1c1543c | [Recovery](#failure-and-recovery) | PASS |
| Repeat broad check | Two finished checks | 4.00 and 3.41 s, no connection errors or tracker changes | Patched bd 1.1.2 --readonly doctor --agent --json | 1c1543c | [Diagnostic](#failure-and-recovery) | PASS |
| Two-way negative control | Accept review links, reject mutual blocking | The two cycle checks agreed on the two cases in a disposable copy | Patched doctor and dep cycles, no remote | 1c1543c | [Control limits](#operations-and-follow-up) | PASS |
| Local files in a fresh clone | Ignore runtime files only | Eight ignored, six tracked controls and three outside paths visible | git check-ignore and git ls-files without global exclusions | 49993d2 | [PR 477](https://github.com/jeremylongshore/cad-ai-agent/pull/477) | PASS |

## Operations and follow-up

Local tracker access recovered in approximately three minutes. The evidence
window covered 20 minutes. No work loss was observed. No recovery guarantee
was measured. The local binary occupies about 179 MiB. Peak memory, CI job
seconds, cancellations, cache hits, total agent usage and billed cost are
unknown. The two isolated graph checks took 3.02 and 2.24 seconds. That
fixture also reported unrelated repository identity and prime command
errors. Only its cycle results counted. No CAD end-to-end trial was required
for the file exclusions.

The recovery restored versioned history. Local runtime metadata was
recreated, including an initially unstamped database version. The ignore
changes address two separate warnings. The scale and provenance epic c9g
still needs independent drawing evidence despite its closed child issues.
The maintainer should retain that requirement.

To retire the local diagnostic, remove the checkout alias after validating a
replacement in isolation. The normal CLI remains available. Revert the two
ignore changes to restore the previous Git behavior. No tracker migration
is needed for either change.

[Documentation index](../000-INDEX.md)
