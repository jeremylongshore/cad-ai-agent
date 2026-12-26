# CAD coordination requirements

**Proposed for review under `cad-dxf-agent-bnf.3`.** The [current scope](../README.md#scope)
describes the available product. The seven outcomes below need independent qualification.
The [release plan](085-PP-PLAN-incremental-release-plan.md) maps each to the live Beads.
Expand a suffix such as `6lb.1` to `cad-dxf-agent-6lb.1` when using `bd show`.

## What an operator should be able to deliver

A coordinator opens the two original revisions and identifies the changed objects. An
estimator can explain a quantity or cost from those objects. A reviewer can reopen the
issued copy, reproduce the evidence and identify any drawing or assumption left out.

| Outcome and user | Acceptance in a clean installation | Boundary |
| --- | --- | --- |
| R1. A BIM coordinator locates a conflict between two IFC4 models | Reproduce a known penetration and its coordinates, distinguish touch and clearance, then open the same two objects and viewpoint in an independent BCF viewer. Record eligible and unsupported objects. See `f29.6`. | Read-only models. Unsupported geometry goes to review. |
| R2. A tool user runs the same analysis from two MCP clients | Both clients match CLI source identities, results and refusal reasons. Invalid consent produces zero writes. A valid grant produces one verified copy. See `7xr.2` through `7xr.4`. | Local workspace only. No shell tool or unrestricted file access. |
| R3. A drafter issues a coordinated 2D set | A reviewer reopens the portable set and reproduces every placement count, associated measurement and approved revision field. Locked targets remain unchanged. See `1kw.12`. | Native DXF first. No writing into external references or protected title blocks. |
| R4. An estimator hands a bid and a question to a recipient | Reconcile each workbook amount and editable request for information with the reviewed JSON, drawing revision and dated rate. Show every exclusion and unpriced item. See `39m.5`. | Rates and purchasing assumptions require human mapping. |
| R5. An engineer reviews a measured condition | An independent calculation agrees within the declared tolerance. Missing jurisdiction, floor, source or inputs cannot yield a pass. See `1n8.4`. | Existing screening remains advisory. No certification or automatic sign-off. |
| R6. A reviewer corrects a scanned sheet | Target at least 30% lower median correction time against paired manual trials, zero observed wrong automatic accepts, and manual recovery for each failed fit. See `jz6.4`. | Report sample size and uncertainty. Suggestions require review. |
| R7. An operator compares model-backed edits | Score verified geometry and refusals separately. Only recommend a provider on a reproducible gain under the same safety and budget limits. See `tzq.5`. | Start offline. No automatic provider change or implicit spend. |

## What counts as a complete 2D issue

**External references.** `6lb.1` resolves only approved files under the drawing root.
Follow the active chain to stop A → B → A and report the chain. Two sibling inserts of B
still contribute two transformed instances. `6lb.2` compares a changed child across both
sets. Mark affected totals incomplete for missing files, uncertain units or excluded
scope. `6lb.3` reopens the portable delivery after the original directory moves.

**Dimensions.** `loo.1` identifies attached linear and aligned controls. After a host
edit, `loo.2` regenerates the measurement and displayed geometry together. Compare the
definition points, value, style, override and unrelated dimensions in a second reader.
Detached, ambiguous and unsupported cases need explicit review. `loo.3` verifies the
preview, undo and delivered copy. Discard the candidate on a verification mismatch.

**Revision rows.** `502.1` recognizes two known templates and reports capacity,
duplicate IDs, ambiguous tags and protection. `502.2` writes only reviewed attributes
on one approved unlocked template. A retry must yield one row. Use a separate record
for protected templates and preserve existing rows and seals. `502.3` compares the
preview and issued sheet. Existing AI revision notes alone cannot satisfy this test.

A complete issue requires all three demonstrations on the same source set. Keep the
originals and declare partial coverage whenever a prerequisite fails.
