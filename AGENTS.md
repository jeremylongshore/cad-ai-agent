# Agent Instructions

## Start here

[Plan](CLAUDE.md#coordination-plan) · [Module workflow](#working-on-a-module) · [AAR and milestone handoff](#after-action-reports-and-public-milestones) · [Run locally](#running-the-tool) · [Session handoff](#session-handoff)

We are building a local-first CAD review tool. An estimator should be able to trace a changed quantity to both drawings. A reviewer should be able to reopen an approved edit, verify the affected handles and recover the originals. Use [Scope](README.md#scope) for supported behavior, [the engineering guide](CLAUDE.md#engineering-map) for code and tests, and [the documentation index](000-docs/000-INDEX.md) for past decisions.

Work from the primary checkout for the shared Beads tracker. In a linked worktree, use [the primary tracker](.beads/README.md). Check for pending local work and confirm the configured remote before pulling.

```bash
git status -sb
bd prime
bd dolt remote list
bd dolt pull
bd show cad-dxf-agent-bnf
bd ready --label cad-plan-26 --type task --limit 0
bd list --status in_progress --limit 0
bd memories cad-plan-26
```

The [coordination plan](CLAUDE.md#coordination-plan) covers seven proposed outcomes. Start with the planning documents and contracts. The first new capability to prove is optional, read-only IFC4 coordination. Dependency fixes, router evaluation and CI measurement can proceed independently. Check `bd ready` for work outside the program too. Use `bd show` and `bd dep list` on the selected ID before claiming it.

The three 2D gaps already have dedicated epics. Reuse the xref (`cad-dxf-agent-6lb`), dimension (`cad-dxf-agent-loo`) and title-block revision (`cad-dxf-agent-502`) epics. Qualify the complete drawing set under `cad-dxf-agent-1kw.12`. A circular drawing reference must terminate with an explicit incomplete result. Two valid placements of one file must both count.

## Verification by change

Run `make lint format-check` from the repository root to check first-party Python, including the web backend, proxy and scripts. The vendored audit harness has its own integrity check, `bash scripts/audit-harness verify`. Choose the [checks for the affected workflow](CLAUDE.md#engineering-map). Use the relevant seeded scenarios below and record any skipped checks and why.

For dimension dependencies, use the [coincident source control](tests/fixtures/revision/README.md#check-coincident-dimension-sources). Compare the workstation export with `cad-analyze dimensions` against the original file and selected handle. Check the locked neighbor, manual text, detached detail, aligned deletion, bad mapping and mismatched report. Verify that a move on shop.dxf blocks approval on style drift. On styled.dxf, scale 31 by 1.5 about the origin, approve and reopen the download in the independent workstation parser. Check 180 mm, FIELD, the two arrows and the locked 120 mm survey control. Run `python -m pytest tests/unit/test_dimension_regeneration.py --no-cov` for the rotated aligned dimension, inch and metric controls and rollback during a second render.

For ARC dimensions, run `python -m pytest tests/unit/test_dimension_arcs.py --no-cov` and the [ARC replay](tests/fixtures/revision/README.md#rotate-an-arc-across-zero). Check both diameter arrows, the radius, a changed sweep and the saved receipt.

For angular and circular dimensions, run `python -m pytest tests/unit/test_dimension_curves.py --no-cov` and the [inch and metric browser replay](tests/fixtures/revision/README.md#turn-a-line-and-resize-a-circle). Reopen each delivery and both history states. Verify the angle sector and arrows, R30, Ø60, FIELD, the unchanged survey and the stored radians. Include a revision with only a radius change and a circle whose association names another source.

For classic POLYLINEs, run `python -m pytest tests/unit/test_dimension_classic.py tests/unit/test_revision_classic.py --no-cov`.
Scale classic-plate.dxf in the workstation. Verify vertices 33–36, the locked
Survey copy 37 and the four readings after undo, redo and installed CLI replay.
Compare bulges, segment widths and both default widths in the revision overlay and delivery.

For lightweight polyline links, run `python -m pytest tests/unit/test_dimension_polylines.py --no-cov`.
Replay the [plate edit](tests/fixtures/revision/README.md#scale-a-dimensioned-plate)
in the workstation. Check the closing edge, fixed datum, locked survey and both
history states. Use the installed CLI to verify the saved review and receipt.

For ordinate dimensions, run `python -m pytest tests/unit/test_dimension_ordinates.py --no-cov`.
Replay the [hole and datum moves](tests/fixtures/revision/README.md#move-a-hole-and-its-datum)
in the workstation. Check the two origins, both leaders, the locked control and FIELD.
Reopen the downloaded DXF and verify the saved receipt with the installed CLI.

For dimension delivery, review the 120 to 180 mm change on the styled shop sheet in
desktop and workstation. Deselect the circle on the angle fixture, review again
and verify both saved history states. Reopen each DXF and replay the exported
receipt with `cad-analyze dimensions SOURCE --issued EDITED --verify RECEIPT`.
Compare `cad-revision dry-run MASTER REVISION --dimensions` with the approved
copy in an independent CAD application. Check stale approvals, dropped responses,
duplicate blocks, missing handles and the literal FIELD label.

For drawing picks, upload an approved mirrored DXF, click the visible endpoint and check the old object-coordinate location misses. Check a tilted native arc against the rendered pixels, partial-ellipse bounds and a paper-space bulged path.

When changing native edit review, compare a mirrored arc with the downloaded DXF. Verify world center, start, end and elevation on a tilted sheet, and click the review row to check the viewer focus.

For layer protection changes, load the locked survey fixture and approve the adjacent coordination edit. Reopen the downloaded DXF and check both handles and the original layer lock.

For PDF redline edits, replay the marked sheet and issued DXF in `tests/fixtures/revision/redline`. Verify a duplicate-label selection in the browser and installed CLI. Reopen the edited DXF and check the selected layout and both native handles.

For PDF-to-model registration, use both comments in `tests/fixtures/revision/registration`. Compare the installed CLI and browser reports, check the four model corners against the grid, and verify that the partly outside comment has no mapped corners.

For selection under a registered PDF comment, use `tests/fixtures/revision/footprint`. Verify the four candidate handles, the protected survey response, and the approved pipe endpoints. Replay the browser preview with the installed CLI and reopen both DXF copies.

For [manual scan scoring](tests/fixtures/revision/README.md#measure-manual-scan-review), run `python -m pytest tests/eval/test_scan_scoring.py --no-cov`. Replay the workstation's picked and corrected locations against both originals. Check a consistent fit on the wrong detail, a retry, an unreadable sheet, an inherited paper size, a changed receipt and a missing observation. Keep synthetic effort separate from blind results.

For manual registration, use `piping-scan.pdf` in `tests/fixtures/revision/footprint`. Check automatic abstention, place corresponding sheet/model points, test reuse across comments, and replay the downloaded manual preview with the installed CLI. Verify the original DXF, the moved pipe endpoints and the locked survey.

When testing a saved manual registration, reopen the location in a new session on another comment. Verify the original PDF frame and native DXF hash, rejected mismatches, recalculated targets and independent approval of the new edit.

For a referenced issue, use [the combined set](tests/fixtures/revision/README.md#issue-a-referenced-sheet). Scale line 84 by two and check dimension 8B, A-102 row 3, both copies of the nested rail and the locked survey. Replay both receipts from a fresh directory. Test a missing rail, a return link to the host and a changed child under the same filename. Require a fresh review after repair.

For [estimate handoffs](README.md#send-an-estimate-for-review), run the fictional office
pair through the installed CLI. Recalculate the workbook without caches in a second reader,
render a long RFI draft to PDF and verify the ZIP from another directory. Check the
partition handles and corrected quantities. Reject a changed rate, edited workbook and
wrong receipt before reissue. Keep the full book private.

For [local MCP review](README.md#inspect-selected-drawings-from-an-mcp-client), run
`python -m pytest -k mcp --no-cov` after installing the checkout with dev extras.
Use the installed `cad-mcp` in separate Python and TypeScript clients. Compare both
with the CLI on the office pair, calibrated slab and piping comment. Recheck handle 43,
the locked Survey 3F, duplicate label, wrong calibration, source replacement,
cancellation and a second request in the same session. Verify the input hashes.
For MCP SDK changes, check the per-request protocol with a handshake client and a 2026-07-28 client. Exercise both export types, a declined form, a wrong code, a superseded request and a reply at expiry. The existing TypeScript client must still open a read-only session.

For [host-approved exports](README.md#save-one-reviewed-file-from-an-mcp-host),
check that default sessions omit `save_as`. Run the [two-client export trial](000-docs/083-AT-ADEC-bim-and-agent-boundaries.md#host-confirmation-trial).
Reopen the new DXF and ZIP. Verify the pipe endpoints, unchanged locked survey,
four pending rows and the same receipt on retry. Exercise expiry, cancellation,
a changed source, a replaced directory and a competing file.

For [IFC tools in MCP](README.md#review-ifc4-models-from-an-mcp-client), run
`python -m pytest tests/unit/test_ifc_mcp.py --no-cov` with the base MCP,
inventory and solid installations. Check both SDK clients against the CLI,
including the mixed-unit plant, missing body, raised duct and BCF selection.
Changing the matrix must invalidate the operator's alignment.

For [empty revision frames](README.md#fill-an-empty-revision-frame), issue A on Model 34 and
reopen the downloaded DXF for B. Check the four new handles and coordinates, untouched source
and first row, then verify the browser ZIP with the installed CLI. Repeat on Issue sheet 43
and check that the locked Control layer and the other layout are unchanged.

For desktop native rows, run `QT_QPA_PLATFORM=offscreen python -m pytest tests/gui/test_native_row.py tests/gui/test_revision_table.py` with PySide6 installed. Use the toolbar on A-301 table 34, reopen the browser plan with its recorded digest and compare R5C2 and R5C3 against the returned DXF. Recheck the saved result with the installed CLI. Change a drawing after checking and verify that no stale receipt is written.

For workstation native rows, run the seeded “reopen a native row plan” test in `web/frontend/e2e/revision-tables.spec.js` and `python -m pytest tests/web/test_native_row.py`. Reopen the plan in a fresh session. Reject a changed digest and a wrong description at R5C4, then verify the corrected return and saved result. Compare the browser downloads byte for byte with the installed CLI and check the active hash and library.

For [native row checks](README.md#check-a-native-revision-row-returned-from-cad), run the installed CLI on `native-before.dxf` and `native-return.dxf`. Verify TH at R5C2, the date at R5C3 and unchanged row 6. Check the same digest on replay. Alter the prior revision, move a label and substitute a different plan. Keep the four returned values intact and shrink the R5C4 block label or shift it to the cell edge. Verify that the error names R4C4 as the reference and no receipt is saved. Run `python -m pytest tests/unit/test_native_row.py`.

For native revision tables, inspect A-301 handle 34 in both native DXFs under
`tests/fixtures/revision/title_blocks`. Check the read-only desktop grid and save the
browser snapshot and comparison. Verify both reports with the installed CLI and the
original DXFs. Expect one changed cell, one cleared cell, four filled cells and three
merged positions for review. Reject a changed report, stale source and resized table.
Check the actual locked Revisions layer, 17 checked cells and a stale MTEXT 3C at
R3C3 with unchanged embedded values. Replay both archived v1 reports. Check one
cached text mismatch and an unsupported nested transform separately.

For native cell formats, open A-301 table 34 in `native-format.dxf`. Check R3C3
against uppercase `%tc1`, the conflict at R4C3, zero and the empty numeric slot in
row 5. Compare the desktop and workstation with the installed CLI. Replay the
archived v2 comparison from `native-issued.dxf` to `native-format.dxf` before
generating a fresh report. Check that a changed stored value fails replay.

For linked native tables, open A-301 table 34 in `native-linked.dxf`. Verify all
17 block positions match and linked content 4F flags R3C3, R4C3 and R5C1 in
the desktop, browser and installed CLI. Replay `native-linked-v3.json` against
that DXF. Verify that the earlier report omits the linked check. Compare the
new snapshot with `native-issued.dxf` and verify the earlier differences stay
separate from the embedded history. For a DWG conversion, check zero-flag
text against stored strings, the uppercase display and explicit empty cells.
Verify an empty numeric cell stays outside the plain blank count. [Linked example](README.md#compare-native-table-cells)

## Working on a module

For [IFC coordination](README.md#review-ifc4-models-in-the-workstation), run
`docker compose -f compose.yaml -f compose.bim.yaml up --build`. From `web/frontend`
run `TARGET=workstation npx playwright test -c playwright.bim.config.js`.
Reopen the review with the installed `ifc-review` command. Check both source
jumps, 0.016 m³, retained exception, independent BCF selection and a changed
note. Exercise both the repeated plant IDs and the incomplete sleeve scope.
Record elapsed time and peak memory with the source hashes. Run
`ifc-review --resume ifc-review.json --verify-bcf coordination.bcf` with
both originals in the recorded order. Compare the verified JSON with the
download. Change a viewpoint and confirm no output file appears.

For IFC4 inventory, run `python -m pytest -k "ifc or bcf" --no-cov` with the
installed BIM extra. Compare both plant fixtures in `tests/fixtures/ifc` with
an independent viewer. Check two elements, the source hash and GlobalIds,
the rotated Level 2 beam at (9, −2, 4.5) m and duct at (11, −3, 5) m.
Verify missing support, duplicate identities and cyclic placement refusals.

For IFC4 federation, follow the [plant alignment example](README.md#align-two-ifc4-models-and-screen-their-bounding-boxes).
Compare the transformed mesh bounds with an independent geometry reader.
Check the B1 and D1 candidate, a stale confirmation, missing Body geometry,
touching faces and the raised duct. Keep solid decisions separate.

For [BCF deliveries](README.md#share-ifc4-clashes-with-a-bcf-viewer), export
the bundled beam and duct in both orders. Compare the topic GUID, replay
with `--verify-bcf`, and change a viewpoint to check refusal. Open the two
originals in an independent viewer, check the selected GlobalIds and confirm
the camera aims at the measured witnesses in the reviewed frame.

For [IFC4 solid checks](README.md#check-ifc4-solids-and-required-clearance),
install the BIM solids extra. Check 0.016 m³ overlap on the bundled pair,
0.2 m separation after raising the duct and 0.05 m through the sleeve in
`tests/fixtures/ifc/sleeved-beam.ifc`. Compare the independent geometry,
reverse the model order and check both pair identity and missing coverage.

Record the design, dependencies and acceptance checks in Beads before changing a module.
Implement on a feature branch. Explain the user-visible change, rationale and verification
in the commit and PR. Run repo-sweep after each module, record its findings in Beads, and
verify the pushed branch. Use [the Claude guide](CLAUDE.md) for architecture and test commands and [the Gemini guide](GEMINI.md) for review priorities.

For [external DXF references](README.md#check-external-dxf-references), run `python -m pytest -k "xref or dimension or revision" --no-cov` and the seeded `web/frontend/e2e/xrefs.spec.js` against the workstation. Replay the circular, remapped, repaired and unloaded browser downloads with the installed CLI from another directory. Verify both steel placements, the separate locked survey, the excluded nested overlay and the exact return edges. A partial report must stay incomplete on replay.

For [portable drawing sets](README.md#save-and-reissue-a-drawing-set), verify the directory and ZIP with `cad-analyze xrefs`. Run `tests/unit/test_xref_delivery.py`, `tests/web/test_xref_delivery.py` and the seeded xrefs browser spec. Restart the API, relocate the library and open an original and a saved edit. Compare host 3E and every unchanged sidecar, confirm the survey lock, reject missing or changed members, stale previews and unrelated files, and reopen a legacy DXF.

For linked path measurements, compare repaired.zip with extended.zip in Documents and the installed CLI. Check the two changed paths, +6 mm total, unchanged host and survey hashes, and preserved lock. Switch to circular.zip and verify a withheld model delta and an unaffected paper layout. [Linked geometry checks](tests/fixtures/revision/README.md#compare-linked-paths)

For client approval, run `python -m pytest tests/gui/test_revision_table.py tests/web/test_revision_table.py tests/unit/test_revision_issue_packet.py` with PySide6 and `QT_QPA_PLATFORM=offscreen`. Check clean process exit. Run `TARGET=workstation npx playwright test revision-tables.spec.js` in the frontend. Compare both ZIPs from each client with `cad-analyze issue-revision source.dxf --verify issue` after extraction and `node web/frontend/e2e/verify-issued-row.js DIRECTORY/issue DIRECTORY/source.dxf` from the checkout. Check the partial run ID, applied line, failed reference, unchanged open drawing and the previous download after a failed retry.

For longer [revision schedules](README.md#detect-a-longer-revision-schedule), run `python -m pytest tests/unit/test_revision_register.py --no-cov`.
Open `title_blocks/register.dxf` in the desktop and browser. Verify the five suggested rows
on Register. Reject reversed history, then issue D into A1, A0, 9F and 9E. Replay each ZIP
with the installed CLI and the independent reader. Check the next row is blank, A–C and
the locked seal survive, and two distinct schedules require an explicit selection.

For revision tables, use [the two-sheet fixture](README.md#preview-a-title-block-revision). Save a template on A-101 and load it on A-102. Check rows 2 and 3, duplicate B, locked cells, manual Grid handles and the native table and xref refusals. Replay both workstation previews with the installed CLI. Check changed input and altered results, then compare both original and working DXF bytes.

For [approved title-block rows](README.md#issue-an-approved-title-block-row), issue the A-101 and A-102 previews separately with the installed CLI. Reopen each directory with `issue-revision --verify` and run `node web/frontend/e2e/verify-issued-row.js DIRECTORY` from the checkout. Compare histories, repeated delivery hashes, linked dimensions and the four changed value lines. Verify refusal of a modified receipt and an incomplete write. Issue the Grid preview from the browser with the installed CLI. Check TEXT handles 80, 81 and 83 and MTEXT 82 in both DXF readers. Verify unchanged history 7C–7F and both ISSUE_BOX instances. Reject a missing rule, duplicate cell, split MTEXT and a protected header.

Use `bd dep add WAITING_ID PREREQUISITE_ID` for a real gate. For a review that feeds findings back to an earlier step, use `bd dep relate FIRST_ID SECOND_ID` and describe the replay condition on both records. Record a concrete defect with `discovered-from`. Check `bd dep cycles` and the ready queue after wiring dependencies. Keep one native parent per task.

Keep sanitized commands, fixture IDs, expected and observed results, failures, fixes and retests on the Bead. Store raw logs, traces, screenshots, customer files and mail receipts in private storage. Reopen exported artifacts independently before claiming a workflow works. A passing classifier test alone cannot verify an edit.

For [evaluation intake](tests/fixtures/revision/README.md#freeze-ifc-scan-and-edit-inputs),
run `python -m pytest tests/eval/test*corpus.py tests/eval/test_revision_scoring.py --no-cov`.
Verify a relocated freeze, copied observations, public fixtures, shared templates,
stale source hashes and a changed metric definition. Keep actual independent
counts separate from generated test results.

For [native edit scoring](tests/fixtures/revision/README.md#score-a-native-edit-run), run `python scripts/run_eval.py` and `python -m pytest tests/eval --no-cov`. Check a duplicate label, a locked neighbor, stale approval, a changed block and both sides of the tolerance. Reverse the observations, reproduce the private receipt separately with the original run and confirm correct refusals earn no edit credit.

For revision benchmark changes, run the scorer on seeded DXF and PDF observations. Compare two runs in different pair orders, then introduce a wrong unit and a missing observation. Verify the correct-job timing count and both individual error reports. [Benchmark comparison](tests/fixtures/revision/README.md#compare-two-workflows-on-the-same-drawing-pairs)

For [engineering review packets](README.md#reconcile-a-second-calculation), run the installed CLI outside the checkout on the 32 ft floor and the 1,120 ft² slab. Check both overlays offline, a changed archive, a blocked route and a conflicting hand value. Verify the recorded comparison. Keep synthetic tests separate from evidence of a qualified second review.

For [single-floor exit routes](README.md#trace-a-route-to-a-designated-exit), run `python -m pytest -k "compliance or egress or corridor" --no-cov`. Replay the 32 ft detour on both units. Confirm the door lies on two boundaries. Block it, move it off the wall, remove a link, and check stairs, a courtyard and an unknown exit. Verify a nearby insertion leaves the CLI and both HTTP screens in review.

For [DXF engineering measurements](README.md#measure-dxf-spans-routes-and-area-ratios), run `python -m pytest tests/unit/test_dxf_measure.py --no-cov`. Compare the feet and millimetre examples using the installed CLI. Verify the 4 ft span, 15 ft projection, 19 ft spatial route and 0.25 area ratio. Replay the rule report and check a blocked span, a broken link and a zero denominator.

For [project rules](README.md#check-a-measured-quantity-against-project-rules), run `python -m pytest tests/unit/test_engineering_rules.py --no-cov`. Recheck the 1,120 ft² slab with the installed CLI. Verify the threshold, an excluded floor and a missing reviewer. Change the rule version or saved finding and confirm replay fails.

For compliance profile changes, run the same labeled rooms, corridor and door in feet, inches and millimeters through CLI and HTTP. Check a paper-only detail, unknown units, a PDF-derived drawing and an opening on another floor.

For corridor screening, rotate a narrow corridor drawn as a closed polyline and as separate LINE walls. Check the same width, length and source handles in both reports. Include a subdivided threshold-width corridor, a bent outline and a wall gap that closes only after snapping.

For native wall measurements, compare an off-grid closed outline and its equivalent split walls. Verify the unchanged area in square feet, meters and millimeters, native intersection and hole coordinates, independent rooms beside a join-dependent gap, a real width change, and archived v12 replay.

For mixed wall paths, compare the closed issued room to the revised open lightweight and classic polylines plus a LINE. Verify +20 ft², all three revised source handles, and replay the saved v11 schedule. Check separate floors, layouts, curved or fitted paths and a snapped corridor gap.

For physical room joins, compare the same open wall gap in feet and millimeters through standalone takeoff and the signed schedule. Verify an explicit tolerance and the native report separately.

For zone totals, exercise a model room and a paper detail together and separately through the CLI and HTTP layout selector. Check a dense skipped plane beside a measured room, then compare an empty layout with an unknown name.

For room classification, compare adjacent rooms in feet and millimeters. Verify the label handle, holes, shared walls and floors, then replay an archived version 7 schedule against its original pair.

For manual realignment, repeat one revision point with a different original point. Check the conflict identifies both pair numbers, the saved overlay survives, and undoing the last pair restores the valid comparison.

For DXF alignment, use the mixed_units_alignment fixture with the native anchors 0,0:50.8,0 and 10,0:304.8,0. Check a −2 inch translation, zero residual, and three unchanged lines in CLI and workstation. Verify a rotated pair in both unit orders and inspect the exported overlay.

For physical quantities, verify the drawing units or the reviewed PDF viewport calibration.
For a PDF, run `cad-analyze inspect-import` to check which geometry survived conversion.
Record a printed sheet number or title with `read-label --confirm-text` after checking
it against the source page. Use `cad-analyze match-sheets` before comparing revisions
and review unresolved pages or layouts. For bid quantities, use the [signed model-space comparison](README.md#compare-quantities-across-two-dxf-revisions) and check excluded geometry before using the totals. Save a portable UTF-8 schedule with `--output evidence.json`. For an existing review, preserve its measurement version. Exercise `review-takeoff --verify` against both original DXFs before issuing a measured schedule. Generate a new comparison to include XYZ line and 3D polyline lengths. Check a sloped run and a vertical riser against their endpoints. Verify saved version 1–7 schedules with their original drawing pair. Check single-drawing takeoff in JSON and CSV when a layer contains measured and unmeasured paths. For a rail redrawn as a spline, verify a tilted rational arc and a multi-span 3D path across units. Check that fit-point-only rails route to review, version 8 schedules replay and version 9 packets reproduce their quantities. Compare the CLI and the measured takeoff HTTP route. For a native elliptical rail, exercise both a tilted full loop and a trimmed arc and verify their handle and physical length in the schedule. For floor area, check that alternating wall elevations cannot close a room and that stacked rooms retain separate elevations, labels and handles. Review overlapping room candidates against the source handles before accepting a floor-area total. Record estimator decisions and export source highlights with [review-takeoff](README.md#review-a-quantity-schedule). [Sheet matching](README.md#match-sheets-across-drawing-revisions) · [Takeoff](README.md#export-a-quantity-takeoff) · [PDF measurement](README.md#measure-a-length-on-a-scaled-pdf-detail)

Save PDF evidence with the measurement command’s `--output` option. Exercise the installed slab review on Windows and Linux. Verify saved PDF quantities with `review-pdf-measurement` against the original PDF and full calibration file. Check trace placement on both the marked sheet and detail for rotated crops.

For routed PDF lengths, verify each leg and the total through `measure-path-pdf`. Exercise undo and cancellation in the picker and a leg crossing a conflicting inset between vertices.

For traced PDF areas, test a concave outline and a differently scaled inset entirely inside a deducted opening. Through `cad-analyze measure-area-pdf`, reconcile the gross area, individual deductions and net area in square feet and square metres. Verify the source page and calibration in the JSON and check that touching openings produce no quantity.
For metric PDF calibration, enter the printed 2 400 mm span with meters selected. Measure the shorter marked opening in millimeters, replay the downloaded evidence, and check that an ambiguous comma or conflicting unit keeps the original picks available for correction.

For printed calibration dimensions, use `tests/fixtures/test_pdfs/architectural_opening.pdf`. Confirm the 12′-6 1/2″ reference as 150.5 in, measure the left opening as 1911.35 mm, and replay the exported measurement against the original PDF with the installed CLI.

For calibration input changes, run `python -m pytest tests/web/test_pdf_ruler.py --no-cov`.
Exercise the same calibration as inline browser JSON and as a local CLI file.
Run the seeded revision table test across a replacement DXF, vector PDF and scan.
The prior delivery stays with its drawing. Only the scan shows the incomplete import warning.

For the browser PDF ruler, open page 2 of the slab addendum, verify picks after rotating the view, measure the printed 32 ft depth and replay the downloaded evidence using the installed CLI. Check page reload, wrong-source calibration and conflicting viewports.

For saved browser PDF evidence, start on page 1 of the addendum, reopen the CLI calibration and length, then inspect the 32 ft trace on page 2. Check both pages of the marked PDF for the original filename, page, quantity and source hash.

For browser PDF routes, insert the missed bend between the ends of the issued slab diagonal. Replay the exported 40 ft and 30 ft legs for a 70 ft open run. Check insert, replace, remove and undo, including a rejected duplicate endpoint.

For browser PDF areas, trace the issued slab and both openings, repair a boundary-touching opening, and replay the downloaded area. Expect 1,200 ft² gross, 80 ft² deducted and 1,120 ft² net.

For workstation first use, check the opening upload, example and Documents controls at 320 px portrait and in short landscape. Open a review ZIP before loading a drawing, export the verified CSV and confirm focus returns to the launch button. Open the office example, inspect Info and send the summary prompt from a narrow viewport.

For DXF takeoff, compare the issued and revised drawings in `tests/fixtures/revision/table_names`. Check that Conduit stays at 128.51 ft and that the distinct layers Straße and STRASSE have opposite 5 ft changes. Verify the +1 and −1 symbol changes, source handles, independently recorded decisions and replay of a saved version 13 packet.

For browser quantity changes, exercise the library dialog with the active office example. Verify the +60.00 ft² change, both original page links, the rejected altered report, and byte-for-byte reproduction of the downloaded CSV with the installed CLI.

For PDF quantity changes, compare the issued slab on page 1 with the addendum on page 2. Use separate calibrations and measurement units. Reopen the JSON using both original PDFs and check the +60 ft² delta, openings, source filenames, page numbers and hashes in the handoff. In a fresh browser session with an active DXF, choose **Open a review ZIP**, reject a changed CSV, then reopen the original ZIP. Check both linked page bytes, the exported CSV/JSON and the regenerated ZIP. Confirm the active drawing and library survive. Give the unopened browser ZIP to the installed `review-pdf-change` CLI from a fresh directory. Compare the output with the delivered CSV byte for byte and verify a modified spreadsheet stops publication. Inspect the sheet and trace detail for each revision.

For the installed PDF example, export the slab outside the checkout and reconcile the two printed opening dimensions to 1,120 ft² net. [Worked example](README.md#try-the-included-slab-plan)

For PDF label editing, exercise the local OCR suggestion on the original page, correct the transcription, confirm it and verify the downloaded JSON with the installed CLI.

For reviewed PDF labels, match S-101 from page 1 of the slab to page 2 of the addendum. Check the title change, reject a label from the other revision, and reopen the downloaded report with the CLI.

For shared review operations, run `python -m pytest tests/unit/test_review_operations.py tests/web/test_review_worker.py` with the web and conversion dependencies installed. Exercise a changed original, an invalid calibration on a second page, explicit pair clearing, and redline approval after replay. Check that a crashed or timed-out worker produces HTTP 503 without a download. [Review boundaries](CLAUDE.md#shared-drawing-review)

For sheet-review changes, verify an exported report against both originals with `match-sheets --resume`. Reopen the same report in the workstation, test a wrong revision, undo a restored pair and compare the download with the CLI output.

For invalid room boundaries, test zero and nonzero signed-area crossings, confirm the source handle in the exported review, and replay a version 10 schedule.

For linear quantities, compare a single pipe in feet with the same run subdivided in millimeters. Verify the source handles, both directions of change, standalone measurements, and replay of the archived version 16 schedule.

For mixed-unit floor rounding at half a hundredth, compare the same floor as one outline and three bays, check both even-cent tie directions, and verify a change across the rounding boundary. Replay the original version 15 schedule.

For floor-area rounding, compare a single 2,000.08 ft² footprint with twenty adjacent rooms on each of two levels. Check both unchanged totals, add a 10 ft² extension upstairs, and replay the version 14 schedule against its original DXFs.

For floor-area changes, verify offsetting gains and losses on separate elevations in feet and millimeters. Check the row handles, the sum across floors, and a saved version 9 schedule against both originals.

For quantity source views, check a real highlighted handle on each original and an added symbol with no before-side evidence. Exercise zoom and a render retry while a draft correction is open.

For [DXF pricing](README.md#price-reviewed-dxf-quantities), replay the office example
with the installed CLI from both the JSON and a verified quantity ZIP. Compare all
four row IDs, the 6.096 m conversion, the explicit zero and the USD 360.04 increase.
Check the June and July rate boundary, expired rates and an open RFI. A changed
spreadsheet or one-cent edit must fail verification. Confirm both source hashes
and the original estimate after an attempted overwrite.

For schedule lookup and CSV changes, use the 32-circuit pair in tests/fixtures/revision/review_queue. Find Circuit 32 using its PDF row-ID prefix while a review filter is active. Open, reopen and correct the row. Check its history and six recorded minutes, then reconcile the complete 32-row library CSV against the returned packet, recipient CSV and installed CLI.

For a DXF packet recipient, open the seeded sender-v13.zip from Documents on a fresh workstation. Reject a changed spreadsheet, inspect both originals, append a four-minute RFI to the sender’s two-minute correction, and verify the downloaded CSV and ZIP with the installed CLI. Reopen the returned ZIP on a phone with the office drawing active.

For historical DXF reviews, load the table_names issued and revised fixtures into the library under new filenames. Measure in feet, reopen the archived review-v13.json, inspect the 128 conduit handles on each original, and verify that the downloaded ZIP retains the recorded +0.51 ft and a separate estimator correction. A fresh comparison should still measure zero change.

For browser review changes, record a correction, download the review JSON, open it on a freshly measured pair and reconcile the corrected CSV against the original measured delta.

For packet manifests, reissue the archived version 13 review and slab comparison with `--with-manifest`. Reopen both in the workstation and run the installed CLI with `--require-manifest`. Compare the CSV after repacking and reject a changed marked sheet, duplicate entry, removed manifest and rehashed wrong original. [Packet checks](README.md#check-every-file-in-a-quantity-packet)

For a quantity handoff, run the installed CLI on the unopened ZIP from a fresh directory. Compare its exported CSV with the delivery, check that modifying the spreadsheet prevents output, and reconcile reviewed rows with the indexed PDF.

For quantity PDF exports, check the page references in the change index against both source pages. Include an unchanged row with a decision, a pending change and a schedule with no changes. Verify both source hashes in the exported document.

For symbol takeoff changes, compare the drawing summary, browser estimate and signed schedule
on a DXF block array. Check one handle for the whole array, then select an area that
contains only the far column. Verify both quantities against native insertion positions.

## After-action reports and public milestones

At planning, epic or phase close, or after an incident, write an after-action report (AAR). Record what changed for the operator, evidence at the tested revision, failures and remediation, remaining limitations and rollback. Use the next available global document number across `000-docs/` and `000-docs/000-aars/`. File new reports as `000-docs/000-aars/NNN-AA-AACR-short-name.md`, update both sections of the [index](000-docs/000-INDEX.md), and link the PR and Bead. Preserve historical filenames. Mark a submitted report as awaiting review until the actual outcome is recorded.

Use the [CAD report template](000-docs/000-AA-TMPL-after-action-report.md). Run `python scripts/check_docs_index.py` before choosing a number and after adding the report. Check open PRs for competing numbers.

For each submitted AAR or newsworthy CAD result, use the operator service to email the configured Grok Bot one public evidence link and a request for an X draft. The private operator service checks public report submissions, releases and qualifying merges. Follow the [handoff commands](CLAUDE.md#milestone-handoff) after submission and flag other significant results there. Examples include an independently reproduced geometry fix, a measured benchmark improvement or a failed experiment that changed our design. Skip routine maintenance.

Keep the recipient, credentials and delivery records outside Git and shared Beads. Never forward raw reports, private drawings, customer identifiers or internal logs. Request a draft only. Publication on X requires a separate decision. If the operator service is unavailable, record the public event and pending handoff on the Bead. Do not send a second copy from another account.

## Running the tool

For image-enabled installs, follow [the Pillow build instructions](README.md#install-the-patched-image-dependency). Run `python scripts/verify_pillow.py` in the installed environment and `make security` in the developer environment. OSV can audit the pinned upstream version before it appears on PyPI. When replacing the temporary source pin with a patched release, update the installer, the provenance check and the version tests together and repeat the Linux, Windows, workstation and PDF trials.

Install the checkout into the active virtual environment with `python -m pip install .`. Run `cad-analyze example` from outside the repository to check that the installed CLI includes the office plans. An older installation can report “invalid choice” for a command present in the checkout. When using the Claude Code plugin, check the requested CLI command against its [installation guidance](plugin/README.md#prerequisite). The CLI analyzes DXFs offline. Start the single-user browser with `docker compose up --build` and open `http://localhost:3000`. Choose **Open example office plan** and send **Summarize this drawing** to verify a first session using the packaged DXF. Check that the document library count stays the same. Run the office-example and local-data-boundary Playwright tests with `TARGET=workstation` against the running Compose stack. Verify that the compiled viewer opens the DXF with external requests blocked and both interface fonts loaded locally. Check that the default hosted build still requires sign-in when `VITE_DEV_AUTH=1` is set. Compose keeps a SQLite library in a named volume. The source-based browser keeps a
SQLite library when `CAD_LOCAL_LIBRARY_DIR` is set. Both local browser setups work without a domain or Firebase credentials. Verify a library change by restarting the backend and reopening a saved entry. For progress resets, keep the edited tab open, clear the saved progress, and check that a fresh library session opens the original while the old edit is still downloadable.
[CLI quickstart](README.md#quickstart) · [Local browser](README.md#run-the-browser-app-locally)

For model-backed edit proposals, configure the desktop or API server with the [chat endpoint settings](README.md#plan-edits-with-a-local-model). Review the proposed operations against the drawing before applying. For viewer selections, check the proposed handles and reopen the downloaded DXF to verify that only the approved geometry changed. After a browser edit, verify the next preview and download against the active revision. For a dropped Apply response, retry with the same plan ID and verify the returned apply ID, downloaded SHA-256 and single undo step. Use Undo and Redo to check the restored geometry.

For the optional Gemini HTTP proxy contract tests, install `proxy/requirements-test.txt` into a separate environment and run `python -m unittest discover -s proxy -p test_contract.py`. This exercises the running proxy and a loopback Vertex fixture, including nested CAD tool messages, authorization, rate limiting and recovery after a failed upstream call.

For Compose model configuration, verify the API receives the operator’s settings, the browser receives none of them, and an approved model-backed label edit reopens in the downloaded DXF.

For approval preview changes, move and rename the same handle twice. Inspect the full plan, a subset and a repeated preview, then reopen the approved DXF and compare its native values. Exercise a paper-space transform, a native rehearsal failure and concurrent requests in the same session.

For planar transforms, disable the model and exercise both APIs with nonzero pivots, offset copies and both mirror equations. Compare the proposal, native preview, downloaded coordinates and revision note. Check a picked paper-space entity and verify undo and redo restore the expected geometry.

For direct handle edits, use a quoted label that contains a delete command. Check both planning routes, a negated follow-up, an out-of-selection command and the order of a compound edit. Approve the intended operations, reopen the native download and compare the label, geometry and untouched handles to the source.

For named label edits, replay a proposal that accurately describes the wrong native label. Verify both planning routes leave it unapplied, duplicate labels require a selection, and the approved download changes only the requested handle.

For [attempt pricing](tests/fixtures/revision/README.md#estimate-the-cost-of-an-edit-run), run `python -m pytest tests/unit/test_chat_attempts.py tests/eval/test_edit_costs.py --no-cov`. Check the HTTP failure, retry and corrected request against the ledger, then reproduce $0.000414 and the four-call reservation. Lower the cap and withhold a counter. Neither case may permit the next reservation. Use only synthetic or approved offline responses.

For model usage receipts, compare each counter to the provider replies across retries and validation corrections. Exercise partial counts and an explicitly reported zero, then open a fresh edit and verify its counters start over. Reopen an approved browser download and verify the changed handle. [Planner settings](README.md#plan-edits-with-a-local-model)

For chat cost limits, use the synthetic rates in [planner settings](README.md#plan-edits-with-a-local-model). Check the first output allowance, missing counts, a retry, a correction, and a provider exceeding its ceiling. Compare the upper bound and limit on both routes and in the workstation. Use a loopback fixture and confirm a zero limit still permits a direct handle edit.

For [planning cancellation](README.md#stop-a-pending-edit), run `python -m pytest tests/unit/test_planner_timeout.py tests/web/test_plan_cancellation.py --no-cov` and the workstation Playwright test in `web/frontend/e2e/stop-planning.spec.js`. Hold a model response, stop the edit and verify Preview is empty. Submit another edit in the same session, release the first response and reopen the approved DXF. Check that the first call keeps its slot until it returns and that no correction or retry follows cancellation.

For chat budget changes, inspect the requested output limit on a retry and validation correction. Check both browser planning routes report exhaustion, clear the pending edit, and accept another edit. [Model settings](README.md#plan-edits-with-a-local-model)

For revision overlay changes, reopen the exported DXF and inspect the change layers. Verify both endpoints of a sloped line, a moved entity’s displacement in world coordinates, and block references with same-name definitions in the two drawings.

For revision approval changes, exercise a 50% text match alongside a valid addition and reopen the delivery to check the original text and new entity. For browser revision bundles, apply twice and verify the downloaded ZIP against the displayed run ID. Change one source after comparison and verify that Apply reports a conflict while the prior run still downloads byte-for-byte. Reopen the updated or partial DXF, check its native coordinates, and compare the operation counts with the receipt. For partial results, reopen an entity with a failed multi-field update and verify every field against its state after the last successful operation. Check its SHA-256 against `output_drawing` and use `op_id` to trace a reviewed change to its decision and delivered entity handle. [Bundle verification](README.md#verify-a-revision-bundle)

When changing planner startup, configure an unavailable model plugin and use an explicit move on a known DXF handle. Reopen the downloaded DXF to verify the displacement. For model-backed prompts, include provider initialization in the job timeout. Exercise a plugin that exits during startup on both browser planning routes. Check for HTTP 502, an empty pending edit, and a successful follow-up in the same session. [Planner settings](README.md#plan-edits-with-a-local-model)

For edited block arrays, compare the signed symbol quantity and its source handle with the number of distinct placements in the reopened delivery. Check spacing against the native overlay across units and approve a move independently of a grid edit. For added block references, reopen an elevated, mirrored instance and inspect the grid positions and attached attributes. For same-name nested definitions, check the original master instance and the added revision instance against their respective world-space endpoints in both the overlay and delivered DXF. For changed definitions on existing instances, approve only some handles, check the before and after shapes on the modified overlay layer, and verify the rejected handles and tags in the reopened output. Replay the saved approvals with the revision file offline. For a tilted block, compare the world-space endpoints of its geometry after registration.

For added drawing labels, reopen the CLI output and the downloaded revision DXF to check elevation, justification, font and raw MTEXT formatting. For registered drawings, verify placement in world coordinates after unit conversion.

For live library backups, keep the original workstation running during the snapshot. Restore the archive into a fresh volume, reopen the edited drawing, compare original and working DXF bytes, and verify that subsequent primary edits stay separate.

For a private workstation on another machine, use the documented SSH tunnel. `CAD_BROWSER_PORT` sets the Compose host port. Verify the published address stays on loopback and that a restored library can open beside the primary one. [Personal remote access](README.md#use-your-workstation-over-ssh)

For a shared workspace, the operator hosts the frontend and API and supplies Firebase
Auth, Firestore and a Google Cloud Storage bucket. A provider-issued HTTPS hostname works. When changing hosted saves, exercise both legacy two-object records and the versioned progress object. Compare the downloaded DXF before and after an interrupted write and retry. Interleave a hosted access-time update and a deletion from different API workers and verify the deleted drawing stays hidden. Interrupt a paginated listing and verify list, usage and upload return HTTP 503. Retry in the sidebar and confirm the previous cards stay visible until the list recovers.
[Shared hosting](README.md#host-the-browser-app-for-a-team)

For hosted DWG builds, verify a supplied ODA package as the API user and run the documented native round-trip check. Build without the optional package as a control. Reopen repeated desktop and browser exports with an independent DWG reader and compare source units, geometry, dimensions and layer locks.

For DWG changes, exercise the configured converter using an absolute path with spaces and a fresh process. From one applied browser edit, request two DWG downloads, check the source geometry and test recovery to DXF when ODA is unavailable. Identify any adapter stand-in in the evidence. [DWG setup](README.md#optional-dwg-support)

For revision layer visibility, move A-101 attribute 50 to a nonprinting layer in a copy of `sheets.dxf`. Check that A-101 stops and A-102 still offers row 3. In a copy of `native-issued.dxf`, move MTEXT 3C to Defpoints. Verify the version 6 warning alongside 17 matching cells, blocked DWG export and retained DXF. Replay a version 5 report with its original inputs.

For native tables in a DWG export, run `python -m pytest tests/unit/test_dwg_export.py tests/gui/test_revision_table.py tests/web/test_download.py`. Upload `native-linked.dxf` from the title block fixtures, move handle 30, and verify that R3C3 blocks DWG delivery while the edited DXF stays available. Check that a failed desktop export preserves an existing file. Reopen two valid downloads with an independent reader and compare the grid, labels, layer lock and moved endpoints.

For rotated native tables, run `python -m pytest tests/unit/test_table_rotation.py`. In the workstation compare the stale 90° A-301 with the upright original. Check R3C3, handle 3C and both angles in the download. Replay an archived version 4 snapshot with its own DXF. With ODA, check the rotation and insertion in a second DWG reader and test refusal when the block and table disagree.

For conversion scheduling, hold one DWG export open. Verify that another session can download its approved DXF before releasing the converter. Queue a second export, apply newer edits, then check that the queued DWG contains the revision requested.

For desktop startup changes, test the frozen executable from outside the checkout with a drawing path containing spaces. Verify the editor title after opening and the original DXF hash. On Windows, verify the DXF and DWG Open with registrations, open the sample DXF in the installed editor, then uninstall and check that both registrations are removed and the source DXF is intact.

For native PDF comment changes, exercise the cropped and rotated pump-room fixture through
`cad-analyze pdf-markups` and the seeded workstation test in `web/frontend/e2e/upload-pdf.spec.js`.
The browser export and CLI must agree on the source hash, page and displayed comment rectangles.

## Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work atomically
bd close <id>         # Complete work
bd dolt pull          # Get shared issue updates
bd dolt push          # Publish local issue commits
```

## Non-Interactive Shell Commands

**ALWAYS use non-interactive flags** with file operations to avoid hanging on confirmation prompts.

Shell commands like `cp`, `mv`, and `rm` may be aliased to include `-i` (interactive) mode on some systems, causing the agent to hang indefinitely waiting for y/n input.

**Use these forms instead:**
```bash
# Force overwrite without prompting
cp -f source dest           # NOT: cp source dest
mv -f source dest           # NOT: mv source dest
rm -f file                  # NOT: rm file

# For recursive operations
rm -rf directory            # NOT: rm -r directory
cp -rf source dest          # NOT: cp -r source dest
```

**Other commands that may prompt:**
- `scp` - use `-o BatchMode=yes` for non-interactive
- `ssh` - use `-o BatchMode=yes` to fail instead of prompting
- `apt-get` - use `-y` flag
- `brew` - use `HOMEBREW_NO_AUTO_UPDATE=1` env var

<!-- BEGIN BEADS INTEGRATION -->
## Issue Tracking with bd (beads)

**IMPORTANT**: This project uses **bd (beads)** for ALL issue tracking. Do NOT use markdown TODOs, task lists, or other tracking methods.

### Why bd?

- Dependency-aware: Track blockers and relationships between issues
- Version-controlled: Built on Dolt with cell-level merge
- Agent-optimized: JSON output, ready work detection, discovered-from links
- Prevents duplicate tracking systems and confusion

### Quick Start

**Check for ready work:**

```bash
bd ready --json
```

**Create new issues:**

```bash
bd create "Issue title" --description="Detailed context" -t bug|feature|task -p 0-4 --json
bd create "Issue title" --description="What this issue is about" -p 1 --deps discovered-from:bd-123 --json
```

**Claim and update:**

```bash
bd update <id> --claim --json
bd update bd-42 --priority 1 --json
```

**Complete work:**

```bash
bd close bd-42 --reason "Completed" --json
```

### Issue Types

- `bug` - Something broken
- `feature` - New functionality
- `task` - Work item (tests, docs, refactoring)
- `epic` - Large feature with subtasks
- `chore` - Maintenance (dependencies, tooling)

### Priorities

- `0` - Critical (security, data loss, broken builds)
- `1` - High (major features, important bugs)
- `2` - Medium (default, nice-to-have)
- `3` - Low (polish, optimization)
- `4` - Backlog (future ideas)

### Workflow for AI Agents

1. **Check ready work**: `bd ready` shows unblocked issues
2. **Claim your task atomically**: `bd update <id> --claim`
3. **Work on it**: Implement, test, document
4. **Discover new work?** Create linked issue:
   - `bd create "Found bug" --description="Details about what was found" -p 1 --deps discovered-from:<parent-id>`
5. **Complete**: `bd close <id> --reason "Done"`

### Issue synchronization

Beads stores issues in Dolt. Run `bd dolt pull` to receive shared updates and
`bd dolt push` to publish local issue commits. Git pushes publish the source
branch separately. The `.beads/issues.jsonl` file is a passive export.

### Important Rules

- ✅ Use bd for ALL task tracking
- ✅ Always use `--json` flag for programmatic use
- ✅ Link discovered work with `discovered-from` dependencies
- ✅ Check `bd ready` before asking "what should I work on?"
- ❌ Do NOT create markdown TODO lists
- ❌ Do NOT use external issue trackers
- ❌ Do NOT duplicate tracking systems

See the [project quickstart](README.md#quickstart) for installation and usage.

## Session handoff

For library comparison changes, run the seeded workstation comparison in Playwright and verify the downloaded quantity packet with `cad-analyze review-takeoff quantity-review.zip`.

For packaging changes, build the wheel from its source archive and run `python scripts/verify_dist.py dist`. Verify the installed office example from outside the checkout. Source archives must exclude local Beads data, caches and environment settings while retaining the example configuration.

1. Record outstanding work in Beads. Add the verification results and sweep findings to each completed module.
2. Run the relevant tests, lint and build. Commit the module on its feature branch and push it with `git push -u origin HEAD`.
3. Open or update the pull request. Explain the user-visible change, rationale, reproducible checks and any remaining limitations.
4. Close completed issues. Run `bd dolt commit -m "Describe the completed work"` for pending changes, then `bd dolt pull` and `bd dolt push` from the configured tracker.
5. Fetch and verify the remote branch contains the intended commit, check the PR status, and report any remaining work. Preserve other contributors' worktrees, branches and stashes.
6. For a [submitted AAR or public milestone](#after-action-reports-and-public-milestones), check handoff status. Record the public URL and outcome on the Bead. Keep the private receipt with the operator.

For linked worktrees, use the configured tracker in the primary checkout. [Beads setup](.beads/README.md)

<!-- END BEADS INTEGRATION -->
