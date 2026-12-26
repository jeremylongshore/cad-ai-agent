# Verifying a priced DXF handoff offline

## Owner report

An estimator can now send the drawing pair, cost workbook and outstanding questions
together. On the fictional office addendum, the recipient reproduced the USD 455.45
increase and traced the partition to handle 43. When the outlet became an open
question, the handoff withheld the schedule total. The recipient still had a
priced subtotal and a question they could answer.

Start with [the office example](../../README.md#send-an-estimate-for-review).
Keep the sender's receipt separate and edit a copy of the draft. Give the full
price book only to people authorized to verify quote selection.

| Record | Evidence |
| --- | --- |
| Scope | Routine report, CAD template 1.0.0. Codex ran handoff checks on 26 December 2026, 09:50–10:07 UTC. The operator holds the private logs. |
| Acceptance | cad-dxf-agent-39m.1 through 39m.5. Reproduce an amount and trace an open question to both source revisions offline. |
| Revisions | [Pricing](https://github.com/jeremylongshore/cad-ai-agent/pull/449) merged at 180d205. [Handoff](https://github.com/jeremylongshore/cad-ai-agent/pull/450) built from that base, tested at 0f0113f and merged at ee693ba. No release or deployment is claimed. |
| Review | Submitted for review. Field accuracy and time savings remain unmeasured. |

## What changed and why

Copying a quantity into a separate bid sheet can hide a correction or turn an
unanswered question into a zero. The workbook and memo now draw from the same
verified review. Four office rows cover an unchanged floor, an included perimeter,
a new partition and an additional outlet. Each side is extended and rounded in
the quoted unit before computing the difference.

The sender keeps the full price book. A recipient can reproduce calculations
from selected quotes. Checking whether the sender chose the correct rate for the
date requires the original book and map. A trusted digest received independently
binds the ZIP, including the original drawings and review history.

## Verification evidence

| Criterion | Expected | Observed | Command and environment | Tested SHA | Evidence | Result |
| --- | --- | --- | --- | --- | --- | --- |
| Installation | JSON works with base dependencies | Office example ran. XLSX without the extra refused cleanly. Source and wheel inventories passed. | Linux, Python 3.12, `uv build`, `scripts/verify_dist.py` and installed `cad-analyze example` | 0f0113f | [Distribution check](../../scripts/verify_dist.py) | PASS |
| Partition | 20 ft at USD 52.50/m | 6.096 m, USD 320.04 base, USD 32.00 waste and USD 52.81 markup. Handle 43 on page 7. | `price-takeoff` with 10% waste then 15% markup | 0f0113f | [Fictional quotes](../../tests/fixtures/revision/pricing/office-book.json) | PASS |
| Workbook | Cached and recalculated amounts agree | Removed 58 and 42 formula caches. All 100 matched after recalculation. Six and eleven printed pages. | openpyxl 3.1.5 and LibreOffice Calc | bb176d0 | [Workbook tests](../../tests/unit/test_estimate_workbook.py) | PASS |
| Open question | Keep reviewer, handles and editable response | Outlet handles 3C and 3E before, plus 44 after. The last of 201 numbered sentences remained visible. Correcting the partition to 22 ft gave a USD 352.04 subtotal change without allowances. Total withheld. | python-docx, Mammoth and LibreOffice Writer to PDF | 960de13 | [Draft generator](../../src/cad_dxf_agent/cli/estimate_memo.py) | PASS |
| Receipt | Reproduce both handoffs | Both ZIPs reissued byte for byte in another directory. Original DXFs and complete JSON matched the sender. | Installed `review-estimate` with selected quotes and separately with private inputs | 0f0113f | [Recipient procedure](../../README.md#send-an-estimate-for-review) | PASS |
| Negative controls | Refuse inconsistent reissue | Altered PDF, DOCX and XLSX each failed despite rebuilt inventories. Changed prices, source and wrong receipt also failed. Earlier verified ZIP remained intact. | Installed CLI and pytest | 0f0113f | [Recipient tests](../../tests/unit/test_estimate_workbook.py) | PASS |
| Field comparison | Independent job and estimator | This check used synthetic fixtures. | No customer trial | 0f0113f | [Qualification plan](../085-PP-PLAN-incremental-release-plan.md) | NOT RUN |

The first clean environment lacked the source digest for Pillow. Reinstalling
with pip initially failed without JPEG headers. Supplying those headers and
reinstalling the pinned source restored provenance. PNG, JPEG and ImageMath
passed before the installed ZIP checks.

## Efficiency and closeout

The pricing and takeoff selection took 82 seconds locally. It passed 309 tests
with two expected failures in existing prompt classification cases. A separate
manifest run passed 16 tests including legacy formats. Handoff trials took
about 17 minutes including setup. The complete ZIP was 117,305 bytes and the
open-question ZIP was 121,500 bytes. [CI checks](https://github.com/jeremylongshore/cad-ai-agent/pull/450/checks)
recorded 25 successful checks, one skipped benchmark and no cancellations. The 24 successful Actions jobs used 2,675 summed job seconds. No rerun was needed. Cache hits, agent usage and billed cost are unknown.

**Recovery.** Keep the verified original if an edit or renderer change stops
reissue. The negative controls preserved its digest. Continue using the prior
JSON workflow and legacy reader if Office export is unavailable. No installer
rollback was necessary because this change has no released installer.

**Next decision.** The release owner should evaluate the office demonstration
under cad-dxf-agent-cyp.1 after the read-only client is ready. Independent
qualification belongs to cad-dxf-agent-7y4.4. Keep these results separate from
customer validation.

[Document index](../000-INDEX.md)
