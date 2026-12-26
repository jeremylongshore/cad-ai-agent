---
name: cad-dxf-agent
description: Analyzes DXF drawings deterministically — ADA/IBC screening, drawing health and QA, quantity takeoff, plain-English summaries, RFI generation, room/zone detection, and revision comparison — with no LLM or API key at runtime. Use when a user has a DXF, two DXF revisions or a saved quantity schedule and wants evidence-grounded drawing analysis. Trigger with "analyze this DXF", "check compliance", "drawing health", "quantity takeoff", "summarize this drawing", "generate RFIs", "detect zones", "compare revisions", or "/cad-dxf-agent".
allowed-tools: Read, Glob, Bash(cad-analyze:*), Bash(cad-revision:*), Bash(python -m pip install:*), AskUserQuestion
argument-hint: a DXF, two DXF revisions, or a saved quantity schedule and the requested check
version: 0.3.0
author: Jeremy Longshore <jeremy@intentsolutions.io>
license: Apache-2.0
compatibility: Claude Code with Python 3.11+ and the cad-dxf-agent CLI; portable instructions can be adapted for hosts that support Agent Skills and equivalent shell/file tools.
tags:
  - dxf
  - cad
  - compliance
  - takeoff
  - drawing-analysis
---

# cad-dxf-agent — DXF Drawing Analysis

## Overview

CAD reviewers manually scan drawings for code compliance, QA defects, quantities,
and ambiguities — slow and error-prone. This skill automates that for DXF files by
driving the deterministic `cad-analyze` CLI (no LLM, no API key, no network) and
reporting the findings in prose.

| Capability | What it answers | Command |
|---|---|---|
| **compliance** | What does the selected built-in screening profile flag? | `cad-analyze compliance FILE [--profile ada\|ibc-2021\|residential]` |
| **health** | Is the drawing clean? (overlaps, text, orphan layers) | `cad-analyze health FILE` |
| **takeoff** | How much of everything? (counts, lengths, areas) | `cad-analyze takeoff FILE` |
| **compare-takeoff** | Which measured quantities changed in model space? | `cad-analyze compare-takeoff BEFORE AFTER --unit ft` |
| **review-takeoff** | Which quantity rows did the reviewer accept, correct or flag for an RFI? | `cad-analyze review-takeoff SCHEDULE.json` |
| **summary** | What is this drawing, in plain English? | `cad-analyze summary FILE` |
| **rfi** | What's ambiguous / needs clarification? | `cad-analyze rfi FILE` |
| **zones** | What rooms/areas are enclosed, and how big? | `cad-analyze zones FILE` |
| **compare** | What changed between two revisions? | `cad-revision --json diff MASTER REVISION` |

## Prerequisites

Check the executable in the active Python environment and its help for the requested command. A source build and an older release can report the same version. For a quantity review, for example, check:

```bash
cad-analyze --version
cad-analyze compare-takeoff --help
cad-analyze review-takeoff --help
```

Look for `--unit` and `--output` on the comparison and `--row` on the review. For a source highlight also check for `--pdf` and the optional drawing dependencies. For entity comparisons check `cad-revision --help` and `cad-revision diff --help`.

If a required capability is missing, explain the gap and the network installation, ask for approval with `AskUserQuestion`, and only after approval install the tested revision into the active virtual environment:

```bash
python -m pip install "cad-dxf-agent @ git+https://github.com/jeremylongshore/cad-ai-agent.git@f2b9cf3db195d68a572a86f34888f27d175513e7"
```

For PDF highlights check the installed image build with `python scripts/verify_pillow.py` from the current CAD source root. If setup is needed, explain the native build prerequisites in README.md under **Install the patched image dependency** and get installation consent as above. If the requirements file or verifier is missing, obtain a current checkout before proceeding with PDF highlights. Base DXF operations work offline without Pillow.

```bash
python -m pip install -r web/backend/requirements-pillow.txt "cad-dxf-agent[draw] @ git+https://github.com/jeremylongshore/cad-ai-agent.git@f2b9cf3db195d68a572a86f34888f27d175513e7"
python scripts/verify_pillow.py
```

Continue with PDF highlights only after verification passes and `cad-analyze review-takeoff --help` lists `--pdf`.

## Instructions

1. Identify the input for the requested task. A drawing analysis takes one DXF. A comparison takes two ordered DXFs. A quantity review takes the saved comparison or review JSON. Ask which revision came first if this is unclear.
2. Quote paths supplied to the shell. For a single drawing, run the selected `cad-analyze` command with `--json`. For entity changes, run `cad-revision --json diff "issued.dxf" "addendum.dxf"`. Its JSON contains counts by category.
3. For a change in quantity, use the requested physical unit. To save evidence use `cad-analyze compare-takeoff "issued.dxf" "addendum.dxf" --unit ft --output "evidence.json"`. Choose a new filename. Use `cad-analyze review-takeoff "evidence.json" --json` to read the schedule and its history. Attribute an acceptance, correction or RFI only when a reviewer supplies that decision.
4. Report the observed values and supporting handles or row IDs where the command supplies them. For compliance, name the selected profile, threshold units and scope of the implemented checks.

See `references/capabilities.md` for the report fields and exit codes.

## Output

Report in prose, not raw JSON. Lead with the headline, then the notable entries:

- **compliance** → `violation_count` + each `findings[]` (`rule_id`,
  `code_reference`, measurements, and `entity_handles`).
- **health** → `score` (0–100) + `issues[]` grouped by `severity`.
- **compare-takeoff** → report signed deltas with their unit, source hashes and any unmeasured geometry.
- **review-takeoff** → use a row ID from the saved schedule. To show its source geometry, supply both original DXFs with `--before` and `--after` and a new filename with `--pdf`. For an entire addendum, check that the installed CLI lists `--pdf-changes`, then use it with both sources and a new filename to export an indexed PDF of changed and reviewed rows.
- **takeoff** → the `items[]` quantities (name / quantity / unit) by category.
- **summary** → `headline`, `plain_description`, key features, and room list.
- **rfi** → the generated questions with severity, location, and entity handles.
- **zones** → detected areas with `inferred_type`, area, confidence, and source
  handles; do not turn an inferred type into a confirmed room label.

Use the handles and layers present in the report. The entity diff summary supplies counts.

## Error Handling

- `cad-analyze` exit `0` = completed without compliance violations; exit `1`
  = compliance violations present (valid JSON remains on stdout); exit `2` =
  invalid arguments, missing file, or unreadable DXF.
- `cad-revision --json diff` exits 1 for detected changes and still returns valid JSON.
- `cad-analyze: command not found` → run the Prerequisites install, then retry.
- Empty `findings`/`issues` means no finding was produced by the implemented
  checks. Report that exact boundary; it is not proof of code compliance or a
  defect-free drawing.

## Examples

**"Check this floor plan for ADA compliance."**
```bash
cad-analyze compliance ./plans/level-1.dxf --profile ada --json
```
Read `violation_count`; if `> 0`, summarize each violation with its rule and
evidence handles, and report the number flagged by this screening profile.

**"How clean is drawing.dxf?"**
```bash
cad-analyze health drawing.dxf --json
```
Report the `score`, then group `issues[]` by `severity` — e.g. "9 overlapping-entity
locations and inconsistent text heights on layer NOTES."

## Safety

- **Read-only by default.** `cad-analyze` and `cad-revision diff` do not modify
  the source DXF. Do not run `cad-revision apply` or `bundle` from this skill.
- **Offline at runtime.** The analysis capabilities make no network calls and
  use no secrets. Package installation is a separate, approved network action.
- **Screening, not certification.** Built-in ADA/IBC/residential rules are
  deterministic checks over supported DXF evidence, not a complete plan review,
  permit approval, or professional/legal determination. Default thresholds
  assume one drawing unit equals one inch. Confirm units, jurisdiction,
  amendments, and drawing completeness with the responsible professional.

Natural-language *editing* and agent-mode tool use require a bring-your-own LLM
provider (`CAD_LLM_PROVIDER=module:Class`) and are not exposed here — this skill
is analysis plus revision comparison only.

## Resources

- `references/capabilities.md` — JSON shape of each report and how to read it.
- Source + issues: <https://github.com/jeremylongshore/cad-ai-agent>
- `cad-analyze --help` / `cad-revision --help` — full CLI surface.
