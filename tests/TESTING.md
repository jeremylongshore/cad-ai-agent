# Testing Policy

Canonical policy thresholds for this repo. The vendored audit-harness reads the
machine-readable values below (e.g. `escape-scan` uses `coverage.line` as the
floor it refuses to let a diff drop beneath), so this file is the single source
of truth for "what bar must a change clear."

## Policy thresholds

```
coverage.line: 65
coverage.branch: 0
mutation.kill_rate: 0
```

- **`coverage.line: 65`** — enforced in CI via `fail_under = 65` in
  `[tool.coverage.report]` (`pyproject.toml`). `escape-scan` REFUSES any diff
  that lowers a coverage threshold below this floor. Raise both together; never
  ratchet down.
- **`coverage.branch: 0`** — branch coverage is measured but not gated yet.
- **`mutation.kill_rate: 0`** — `mutmut` is configured (`[tool.mutmut]` in
  `pyproject.toml`, three core modules) but not yet gated in CI. Set a real
  floor here when the mutation run is promoted to a required check.

## Enforcement layers in CI

| Layer | Where | Status |
|-------|-------|--------|
| Lint / format (ruff) | `ci.yml` → `lint` | required |
| Types (mypy) | `ci.yml` → `typecheck` | required |
| Unit/integration/web tests + coverage floor | `ci.yml` → `test` | required |
| Architectural drift | `ci.yml` → `drift-check` | required |
| **Harness hash-pin (`verify`)** | `ci.yml` → `audit-harness` | required |
| **Escape-scan (diff)** | `ci.yml` → `audit-harness` | required (PRs) |
| Bias count | `ci.yml` → `audit-harness` | advisory |
| Architecture rules (`arch`) | `ci.yml` → `audit-harness` | advisory (no rule config yet) |

### Which changes run the full suite?

CI compares the checked-out tree with the PR event base or the previous main
commit. It always runs drift detection, harness verification and the applicable
security workflows. Two summaries, `ci-summary` and `wheel-summary`, fail on
missing results, failed checks or an unexpected skip.

| Changes in the entire diff | Lint, types and coverage matrix | Installed Linux and Windows examples |
| --- | --- | --- |
| Edits confined to root AGENTS.md, CLAUDE.md and GEMINI.md | Skip | Skip |
| Edits to root README.md or CHANGELOG.md, optionally with those guides | Skip | Run because the source archive includes these files |
| Any other path, addition, deletion, rename, mode change or uncertain base | Run | Run |

The full Python 3.12 job installs the GUI extra and starts an offscreen Qt
application before running the suite. The 3.11 job exercises the headless
installation. To reproduce the desktop checks in a development environment,
install the GUI extra and run `QT_QPA_PLATFORM=offscreen python -m pytest tests/gui`.
Check that the Qt cases ran when reading the pass and skip counts.

The benchmark follows the coverage matrix on main pushes. Manual dispatch
runs the full test and installation workflows when each is selected. Superseded
PR runs of these two workflows are cancelled. Pushes run independently.
Use `python -m pytest tests/unit/test_ci_scope.py` to replay the selection
and failure cases. Compare job times separately from pass/fail decisions.

## Promoting advisory gates

The harness can do more than is gated today. To promote a gate from advisory to
required:

1. **Architecture rules** — add an `.importlinter` contract (layered:
   `models` ← `core`/`llm` ← `cli`/`ui`/`web`), then make the `arch` step
   blocking.
2. **Mutation** — wire a `mutmut run` step, set `mutation.kill_rate` above, and
   make it blocking.

After any change to a pinned policy artifact, re-run `scripts/audit-harness init`
and commit the updated `.harness-hash` in the same change.
