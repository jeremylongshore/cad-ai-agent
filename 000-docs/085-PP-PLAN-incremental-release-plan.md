# Incremental release plan

**Proposed for review.** This map records the acceptance boundaries. Beads owns the
live work, blockers, decisions and review history. Resolve IDs by adding the
`cad-dxf-agent-` prefix. For example, run `bd show cad-dxf-agent-1kw.12` and
`bd dep list cad-dxf-agent-1kw.12` before qualifying a drawing set.
Use `bd ready --label cad-plan-26 --type task --limit 0` for available work.

[Requirements](081-PP-PROD-cad-coordination-requirements.md) ·
[Architecture](082-AT-ARCH-cad-coordination-blueprint.md) ·
[Boundary decisions](083-AT-ADEC-bim-and-agent-boundaries.md) ·
[Evidence](084-TQ-TEST-evidence-and-model-evaluation.md)

## Acceptance map

| Contract | Evidence owners in Beads | Prerequisite and decision |
| --- | --- | --- |
| Baseline | `bnf.1`, `bnf.2`, `bnf.3`, `bnf.4`, `bnf.5`, `bnf.6`, `bnf.7` | Reconcile tracking and index before review. Installation qualification requires the reviewed plan, security resolution, dependency gates and honest scoring. |
| CI | `bnf.8`, `bnf.9` | Measure before selecting checks. Timing is informational. Preserve security and the coverage floor. |
| Shared evidence | `7y4.1`, `7y4.2`, `7y4.3`, `7y4.4` | Review the plan before freezing identities and selecting independent cases. Service and packet implementations share the identity contract. |
| R1 · IFC4 | `f29.1`, `f29.2`, `f29.3`, `f29.4`, `f29.5`, `f29.6` | Begin the optional reader experiment after plan review. Combine it with the identity contract for inventory. Verify placement, geometry, packet and viewer before the two-model trial. |
| R2 · MCP | `7xr.1`, `7xr.2`, `7xr.3`, `7xr.4` | Require read-only client parity before adding grants or BIM. Grants depend on packets. BIM tools depend on the two-model trial. |
| R3 · Xrefs | `6lb.1`, `6lb.2`, `6lb.3` | Inventory references, reconcile transformed instances with the service and prove portability. |
| R3 · Dimensions | `loo.1`, `loo.2`, `loo.3` | Associate supported controls, regenerate on an approved copy and verify undo and delivery. |
| R3 · Revisions | `502.1`, `502.2`, `502.3`, `1kw.12` | Row writes require template mapping, regeneration and packet evidence. Integrated acceptance requires all three delivery checks. |
| R4 · Estimate | `39m.1`, `39m.2`, `39m.3`, `39m.4`, `39m.5` | Map dated rates before computing signed differences. Workbook and memo require the same reviewed amounts and packet. Verify both as a recipient. |
| R5 · Rules | `1n8.1`, `1n8.2`, `1n8.3`, `1n8.4` | Version each rule before measurements and floor-specific egress analysis. Require a reproduced calculation and packet. |
| R6 · Scans | `jz6.1`, `jz6.2`, `jz6.3`, `jz6.4` | Establish an independent manual baseline before proposing reversible corrections and comparing paired outcomes. |
| R7 · Evaluation | `tzq.1`, `tzq.2`, `tzq.3`, `tzq.4`, `tzq.5` | Correct routing evidence feeds both edit labels and metering. Require both and service parity for offline replay. Live spending requires separate consent. |

Use reciprocal review links to exchange findings between implementations. Only
blocking dependencies determine readiness. A circular drawing reference is a data
case that the resolver must terminate and report.

## Demonstration, release and recovery

The demonstration (`cyp.1`) joins the read-only comparison tool and workbook
export on the office fixtures with explicitly fictional rates. Show both source
references. Keep this demonstration separate from independent qualification.

The coordination release (`cyp.2`) needs installation qualification, the two-model
trial and parity across both MCP clients. The drawing issue release (`cyp.3`) needs
the same installation qualification, verified drawing set, recipient estimate and
host-authorized copy. Release either independently when qualified. Neither requires
paid model trials. Final program review (`cyp.4`) also accounts for engineering,
scans and the documented provider decision.

For each release compare the tag with the tested SHA. Exercise a clean source
archive, wheel, installed desktop, plugin and workstation. Reopen historical packets.
Record explicit platform gaps. Withdraw a failing candidate, keep the last verified
installer and disable the affected optional adapter. Verify originals and prior
packet replay after recovery. Update public scope and release notes only for proved
behavior.

The owner reviews the scope and boundaries, including viewer compatibility, SDK
selection and permitted datasets. Record the decision on `bnf.3`. At actual planning
close, rescan the sequence, use the [full report](000-AA-TMPL-after-action-report.md)
and link the reviewed revision, evidence and any unresolved decisions.
