# CLAUDE.md

Use this guide for architecture, planner behavior, and test commands. Follow the shared [module workflow](AGENTS.md#working-on-a-module) and [session handoff](AGENTS.md#session-handoff) for Beads, branches, PRs, and repo sweeps.

<!-- bd-doctor-divergence: ok -->

## What This Project Is

The CLI, desktop editor and browser workstation help people inspect DXF drawings, compare revisions, measure quantities and review proposed edits. The browser and CLI also support calibrated PDF measurements. The planner proposes structured operations. Validators and the edit engine enforce permissions and write an approved copy. Keep the original drawing, physical units and source handles traceable through every export.

Start with [supported features and limitations](README.md#scope). The single-user workstation runs at `http://localhost:3000` with a local SQLite library and needs neither a domain nor Firebase. [Shared hosting](README.md#host-the-browser-app-for-a-team) uses operator-managed Firebase and cloud storage.

## Coordination plan

Read the [seven requirements](000-docs/081-PP-PROD-cad-coordination-requirements.md) and the [acceptance map](000-docs/085-PP-PLAN-incremental-release-plan.md) for the proposed design.

Read [the startup procedure](AGENTS.md#start-here) before claiming work. The shared tracker holds current status, acceptance criteria and owners. Use `bd show cad-dxf-agent-bnf` for the program index, `bd list --all --label cad-plan-26 --limit 0` for all mapped items and `bd ready --label cad-plan-26 --type task --limit 0` for executable work. The [epic registry](#epic-registry) describes earlier development.

The baseline (`cad-dxf-agent-bnf`) covers documentation, evaluation, dependency checks, CI and release qualification. The shared contracts (`cad-dxf-agent-7y4`) cover identity, physical units, evidence, review packets and independent test data. The following outcomes are **proposed**. Use the full ID by prefixing each suffix with `cad-dxf-agent-`.

| Outcome | Epic suffix | Evidence needed |
| --- | --- | --- |
| IFC4 coordination | `f29` | After the specification, start with `f29.1`. Reproduce a clash between two models and run the base CLI without BIM extras. |
| Local Model Context Protocol (MCP) tools | `7xr` | Two clients agree with the CLI. The host controls approval and destination. |
| Complete 2D drawing sets | `6lb`, `loo`, `502` | Resolve nested xrefs, regenerate associated dimensions and approve one revision row. Reopen the set under `1kw.12` and verify locked layers. |
| Priced estimates and RFIs | `39m` | Trace workbook and memo amounts to reviewed quantities, source revisions and a dated price book. |
| Engineering checks | `1n8` | Replay [PDF project limits](README.md#check-a-measured-quantity-against-project-rules) with `review-pdf-measurement --rules`. Use [measure-dxf](README.md#measure-dxf-spans-routes-and-area-ratios) for selected spans, connected paths and ratios. See `core/engineering_rules.py` for the four outcomes. Trace [single-floor routes](README.md#trace-a-route-to-a-designated-exit) with `core/egress.py`. Use [review-engineering](README.md#reconcile-a-second-calculation) and `core/hand_check.py` to reconcile a second calculation. Proximity alone requires review. |
| Scan assistance | `jz6` | Use [manual scan scoring](tests/fixtures/revision/README.md#measure-manual-scan-review) to replay location exports against independent corners. Compare suggestions with manual review on held-out sheets and preserve manual recovery. |
| Model evaluation | `tzq` | Use the [native edit scorer](tests/fixtures/revision/README.md#score-a-native-edit-run) after joint intake. Use [attempt pricing](tests/fixtures/revision/README.md#estimate-the-cost-of-an-edit-run) for recorded requests and offline reservations. Separate intent, safe refusal and verified edits. Start offline. Live trials require approved data, provider and spend ceiling. |

Use [the evaluation intake](tests/fixtures/revision/README.md#freeze-ifc-scan-and-edit-inputs)
to check shared project splits before tuning. Run `python -m scripts.check_evaluation_corpus --help`
from the checkout. The revision scorer still reads the original v1 manifest.
Keep raw inputs, rights receipts and reviewer records outside Git.

Release qualification lives under `cad-dxf-agent-cyp`. Distinguish the source revision, installable artifact and observed deployment. Keep the [changelog](CHANGELOG.md) limited to actual changes.

## Engineering map

Run commands from the repository root in the active development environment. Use the [module-specific checks](AGENTS.md#working-on-a-module) for the behavior you change.

| Question | Where to look | First check |
| --- | --- | --- |
| What changed between drawings? | [Comparison](src/cad_dxf_agent/core/comparison/), [reviewed takeoff](src/cad_dxf_agent/core/takeoff_review.py), [revision fixtures](tests/fixtures/revision/README.md) | `cad-analyze example` should report +20 ft of partitions and one added outlet. |
| Can this edit be applied? | [Validators](src/cad_dxf_agent/core/validators.py), [edit engine](src/cad_dxf_agent/core/edit_engine.py), [revision notes](src/cad_dxf_agent/core/revision_notes.py) | `python -m pytest tests/unit/test_validators.py -q`, then reopen the approved copy and compare untouched handles. |
| Why did a prompt route this way? | [Intent router](src/cad_dxf_agent/llm/intent_router.py), [evaluation cases](tests/eval/), [standalone scorer](scripts/run_eval.py) | Run `make scorecard` and `python scripts/run_eval.py` separately. Record exact mismatches and expected failures. |
| Does the workstation work offline? | [API](web/backend/), [browser scenarios](web/frontend/e2e/), [local setup](README.md#run-the-browser-app-locally) | Start `docker compose up --build`. In `web/frontend` with Playwright installed, run `TARGET=workstation npm run e2e -- office-example.spec.js local-data-boundary.spec.js`. |
| What can a new user install? | [Packaging verifier](scripts/verify_dist.py), [plugin](plugin/README.md), [quickstart](README.md#quickstart) | Install with `python -m pip install .` in a clean environment. Run `cad-analyze example` outside the checkout. |

## Milestone handoff

Follow the [AAR filing and privacy rules](AGENTS.md#after-action-reports-and-public-milestones). The optional `cad-journey` helper belongs to the operator workstation. The CAD app, CI jobs and contributor machines need no mail credentials.

Use the [CAD report template](000-docs/000-AA-TMPL-after-action-report.md). Run `python scripts/check_docs_index.py` before choosing a number and after adding the report. Check open PRs for competing numbers.

The local timer checks GitHub every 20 minutes while the workstation is available. New numbered AARs qualify when submitted for review in a non-draft PR from a maintainer or collaborator in this repository, or when added directly to main. Published stable version releases and merged PRs titled with `feat:` or `perf:` (including scopes) qualify automatically. A merged PR with the `newsworthy` label also qualifies. For another significant public result, use its merged PR number below. Report submission, merge and release are distinct facts.

```bash
# Inspect the last scan and delivery outcomes. Preview new events without sending.
~/.local/bin/cad-journey status
~/.local/bin/cad-journey check
systemctl --user status cad-journey.timer --no-pager

# For a verified milestone outside automatic detection, replace PR_NUMBER.
~/.local/bin/cad-journey milestone PR_NUMBER
~/.local/bin/cad-journey milestone PR_NUMBER --send
```

The timer and manual commands share a private delivery record. Use `systemctl --user stop cad-journey.timer` to pause checks and `systemctl --user start cad-journey.timer` to resume. Check for an existing receipt before acting. A pending or uncertain send needs reconciliation against the sender's Sent folder before retrying. Record only the public URL and handoff status on the Bead. The email asks Grok to draft an X post for review. It grants no posting authority.

## Shared drawing review

Use `core/review_drawings.py` for DXF quantity comparisons and sheet matches, `core/review_measure.py` for calibration and traces, `core/review_pdf_change.py` for verified deltas and `llm/review_redline.py` for native proposals and replay. Keep geometry and historical readers in the existing engines. A redline that still needs review is a valid result. Only replay of an exact approved preview may write a new DXF.

The workstation stages uploads and constructs a `ReviewJob` in `core/review_jobs.py`. Only the server chooses paths. `web/backend/review_worker.py` starts `cli/review_worker.py` with a bounded JSON message for sheets, PDF changes or redlines. The worker writes files in a fresh private workspace. Keep PDF and sheet jobs within 180 seconds and redlines within 120 seconds. Translate `ReviewError.reason` at the boundary and keep private paths and parser diagnostics out of responses. CLI formatting belongs to the command adapters.

Run `python -m pytest tests/unit/test_review_operations.py tests/web/test_{review_worker,pdf_changes,pdf_redline,pdf_ruler,sheet_matches,document_compare}.py` in Bash. Replay the seeded workstation sheet, slab, redline and quantity cases. Compare the downloaded report or approved DXF with the installed CLI.

## Title-block revision review

`core/revision_table.py` inventories top-level INSERT attributes, sheet text and native tables. Keep the reusable template identity separate from the exact source hash of a preview. Both `cli/revision_table.py` and the authenticated `/api/revision-table` route use the same resolver. The workstation reads the current working DXF under the session lock. The preview endpoint never writes. Automatic AI notes remain independent.

`core/revision_visibility.py` checks layer and entity visibility during preview, issue and native table inspection. Version 6 adds `graphics.plot_issue` for the first known exclusion on the table or its supported block graphics. Keep the cell check count independent and preserve replay of earlier reports. Run `python -m pytest tests/unit/test_issue_revision.py tests/unit/test_issue_set.py tests/unit/test_table_graphics.py tests/unit/test_dwg_export.py` and the two nonprinting cases in `revision-tables.spec.js`.

For a revision frame without placeholder entities, `core/revision_frame.py` derives row positions from the outline, rules and four headers. Keep vacant handles empty until approval. `core/issue_frame.py` checks the original records, advances HANDSEED and inserts four TEXT entities. The browser checks the allocated handles against the downloaded records. Run `python -m pytest tests/unit/test_revision_frame.py tests/web/test_revision_table.py tests/gui/test_revision_table.py` and the seeded `revision-tables.spec.js` against the workstation. [CLI example](README.md#fill-an-empty-revision-frame)

Browser and desktop DWG exports share `core/dwg_export.py`. Keep native table readback inside the browser conversion slot and the desktop staged save. Check linked cells by address because the set of readable positions can change without changing the count. Run `python -m pytest tests/unit/test_dwg_export.py tests/web/test_download.py tests/gui/test_revision_table.py` and the stale table case in `revision-tables.spec.js`. [DWG setup and limits](README.md#optional-dwg-support)

For an operator-edited native row, `core/native_row.py` reconstructs the plan from the original drawing and compares the returned table. The CLI uses `revision-table --native --entry` for planning and `--check-row` with the saved plan digest for the return. The workstation passes the selected source and bounded uploads through `web/backend/revision_table.py` and the private review worker. `NativeRow.jsx` keeps the reviewed plan bytes intact across sessions. Qt uses `ui/native_row.py` from the active desktop history snapshot. `ui/revision_job.py` runs file work outside the event loop. The CLI, desktop and workstation worker all use `check_native_row(..., verify=...)` to replay saved checks. Use the block-local NativeTableGrid for the new labels. Match each to the preceding row in its own column, using the header for a first issue. Review actual plot legibility separately. Keep these read-only models separate from issue approvals. A CAD save may renumber TABLESTYLE and CELLSTYLEMAP. Compare the owned records. [Worked example](README.md#check-a-native-revision-row-returned-from-cad)

For ACAD_TABLE, `core/native_table.py` reads counts before the first cell because groups 91 and 92 recur inside cells. Read the layer from AcDbEntity group 8 because the library can report a default layer for these records. `core/table_graphics.py` checks local MTEXT anchors and bounded proxy TEXT2 records against the native grid, including merged spans. Version 3 retains typed values and checks a supported uppercase display against the graphics. Version 4 also checks the local TABLECONTENT copy via `core/table_content.py`. Version 5 checks AcDbBlockReference angle 50 against AcDbTable direction 11. The proxy matrix maps local text to the sheet. Compare the local anchors directly to the grid after verifying the transform. Run `python -m pytest tests/unit/test_table_rotation.py` and the rotated workstation comparison. Verify the extension dictionary, XRECORD and content object owners before reading the bounded grid. Keep external links and fields unevaluated. For replay, use the saved version on both inputs. Version 1 covers embedded values and version 2 adds graphics without typed interpretation. Keep the embedded cell grid separate from writable handles. Compare only matching layout, handle and size. Treat imported snapshots as unverified until the CLI replays both drawings. Exercise `python -m pytest tests/unit/test_native_table.py tests/unit/test_table_graphics.py tests/unit/test_native_values.py tests/unit/test_table_content.py tests/gui/test_revision_table.py tests/web/test_revision_table.py` and the workstation `revision-tables.spec.js` against the [sample pair](README.md#compare-native-table-cells).

The Qt dialog in `ui/revision_table.py` and the authenticated `POST /api/revision-table/issue` route call `core/issue_packet.py`. Require a named approval bound to the exact preview bytes. Package the active snapshot with its replayable delivery without changing session history. Resolve a browser run only from the owner’s verified archive, including partial results. Preserve the previous ZIP if another attempt fails. Exercise the desktop and browser checks in AGENTS.md and compare the extracted receipt with the installed CLI.

`core/issue_revision.py` qualifies the three-row ISSUE_BOX template after replaying the approved preview. For a text grid, `core/revision_grid.py` derives the row count from the left edge and checks all four columns against the full rulings, headers and original native records. The CLI `--detect-grid`, Qt and browser share the sheet inventory. A suggestion only fills the mapping. Rebuild the complete rectangle from the selected first cell on issue and readback, including every blank future row. Check every cell and rule for protection before writing. Keep the snapshot, raw DXF value substitution and dimension readback inside the same staging operation. Only publish a complete directory. On retry or verification compare every delivered file with the reproduced result. The reviewer string records the operator's claim.

For a referenced host, `core/revision_table.py` binds the preview to a verified portable set. The browser retrieves the original from the session owner's library. The review worker packages the current host before checking the row. `core/issue_revision.py` rechecks the set and delivers the stamped host with unchanged children. Use [the combined fixture](tests/fixtures/revision/README.md#issue-a-referenced-sheet) to check missing and circular references, stale approvals and recipient replay.

Run `python -m pytest tests/unit/test_issue_set.py tests/unit/test_issue_revision.py tests/unit/test_revision_table.py tests/web/test_revision_table.py`. From `web/frontend`, run `TARGET=workstation npx playwright test revision-tables.spec.js` against the running workstation and follow the [CLI replay](README.md#preview-a-title-block-revision).

## Native dimension review

`core/dimension_links.py` reads the AcDbDimAssoc subclass separately from reactor and owner tags. `core/dimensions.py` traces the pre-edit source, including model and paper layouts. The CLI and `EditPreviewBuilder` use the same read-only report. `DimensionReview.jsx` shows the result before approval. Never derive a source handle from geometry alone. `core/dimension_graphics.py` must render an unbound copy into a separate document. Use `tests/unit/test_dimension_graphics.py` for issued styles that differ from the actual arrows and text. Run `python -m pytest tests/unit/test_dimension_dependencies.py` and `TARGET=workstation npx playwright test dimensions.spec.js` from the frontend for the browser test. [Installed replay and mapping](README.md#check-dimensions-before-an-edit)

`core/dimension_regeneration.py` resolves endpoints after the entire approved batch. Keep pre-edit `dimension_report` evidence separate from proposed or delivered `dimension_updates`. Both `EditEngine` and `RevisionApplier` must verify the staged DXF, including any optional revision note, before publishing it. Run `python -m pytest tests/unit/test_dimension_regeneration.py --no-cov` from the root. In the seeded browser replay, check a blocked style mismatch on shop.dxf and independently read the approved 180 mm copy from styled.dxf. Detached or unsupported annotations still need review.

For [lightweight and classic polyline links](tests/fixtures/revision/README.md#scale-a-dimensioned-plate),
resolve group 91 as a one-based edge only for a single native edge reference.
Check the parameter, definition point and source reactor before editing.
Keep the vertex count and closure in each pick. Restore the point array as
well as the DXF attributes if revision regeneration fails.
Classic POLYLINEs store separate VERTEX records. Check both edge handles in
`core/dimension_links.py` and keep the records when applying an approved
shape in `core/comparison/polyline.py`. Run the classic replay in AGENTS.md.

For [ordinate dimensions](tests/fixtures/revision/README.md#move-a-hole-and-its-datum),
`core/dimension_forms.py` maps association slots to the origin and feature.
Group 14 is the leader end. Preserve its offset from the feature. Group 51
stores the clockwise frame angle and bit 64 selects local X. Verify the axis
even if the two readings are equal.

For a saved dimension receipt, `core/dimension_delivery.py` rebuilds the expected
changes from the actual DXF pair. The desktop worker rehearses a frozen selection
via `EditPreviewBuilder`. `DrawingHistory` keeps the receipt with its saved copy.
The browser exports the successful Apply result separately from its dependency
preview. Run `python -m pytest tests/unit/test_dimension_delivery.py tests/gui/test_dimension_review.py --no-cov`
with PySide6 and `QT_QPA_PLATFORM=offscreen`, then run the workstation dimension
tests above. Check the [installed replay](README.md#check-dimensions-before-an-edit)
against both original files.

`core/dimension_forms.py` resolves the angular sector from the issued arc point and rays. The native measurement and renderer use radians, while reviewer values use degrees. Check ARC primitives and both arrow positions. Circle size changes arrive in `RevisionApplier` as attribute operations. Keep them in dependency discovery and the successful edit set. For center snaps, verify the forward handle, source reactor and rim together. For a planar ARC, `ArcCenter` records the original limits. Rotate the spoke by the change in start angle, reject changes in sweep and verify both diameter contacts. Delivery replay compares both angles even when the center and radius stay fixed. Use [the two-unit replay](tests/fixtures/revision/README.md#turn-a-line-and-resize-a-circle).

## External DXF references

`core/xref_files.py` confines lookups to an indexed directory or ZIP. Never resolve a drawing-supplied name against the process working directory. `core/xref_graph.py` caches sources separately from the active insertion ancestry. Apply native INSERT scales once, use the child's insertion base, and retain repeated placements. A cycle affects only its active path. `models/xrefs.py` defines the report and layout-specific gaps.

The CLI takes an explicit root or archive. `core/xref_package.py` stages the reachable native members with a v1 manifest. `core/xref_delivery.py` rebuilds the reviewed working revision. `web/backend/drawing_sets.py` uses the existing user-scoped store. A set record stores ZIP bytes. Verify its digest and call `original_host` before using a single-DXF reader. The saved working bytes are a DXF. Keep original and saved progress separate. [Delivery replay](tests/fixtures/revision/README.md#reopen-a-portable-set)

The authenticated `/api/xrefs` route accepts only a staged archive and runs the same resolver in a disposable worker. See `ReferenceCheck.jsx` for the review controls. Run `python -m pytest tests/unit/test_xrefs.py tests/web/test_xrefs.py` and replay [the seeded checks](tests/fixtures/revision/README.md#check-a-relocated-drawing-set). For placed paths, `core/xref_geometry.py` visits the graph during resolution. `core/xref_paths.py` measures native XYZ lengths independently of the sampled XY display in `ReferenceGeometry.jsx`. Keep source handles scoped to their drawing and placement. Use `cad-analyze xrefs` with `--geometry` or `--compare-archive` and replay the download with `--verify`. Single-file editing and takeoff remain separate.

## Local MCP review

[Run a local client](README.md#inspect-selected-drawings-from-an-mcp-client).
The optional Python SDK runs in `cli/mcp_server.py`. Keep protocol output on stdout.
`cli/mcp_approval.py` handles both the 2025-11-25 host form and the 2026-07-28
input request. Keep the challenge and original deadline in the server process.
Bind the retry to the same report, destination and confirmation text. Recheck the
deadline before publishing. Run both client modes in `tests/unit/test_mcp.py`.
`cli/mcp_contract.py` defines the exact tool list and strict argument models.
`cli/mcp_workspace.py` pins the host's files. The disposable `cli/mcp_worker.py`
calls the same review functions as the CLI on private copies. Keep paths, grants,
model credentials and writes out of client arguments. Run `python -m pytest -k mcp --no-cov`
and compare the [two clients](000-docs/083-AT-ADEC-bim-and-agent-boundaries.md#local-client-trial)
from an installed wheel. Disable the adapter and retain CLI review on disagreement.

Only an explicit host `--save-as` adds the `save_as` tool. It takes a session
report ID. Keep confirmation on the MCP form channel. The host must display
the form for human review. `cli/mcp_output.py` checks the fixed destination,
publishes the verified file without replacement and checks the receipt on
retry. Reuse native redline replay and quantity packet readers in the worker.
Keep row decisions pending. [Host confirmation trial](000-docs/083-AT-ADEC-bim-and-agent-boundaries.md#host-confirmation-trial)

For [IFC sources](README.md#review-ifc4-models-from-an-mcp-client), keep native
imports in the worker. `cli/mcp_ifc.py` probes readers and uses the existing
inventory, federation, solid and BCF services. Only the operator can configure
a reviewed alignment ID. Use `tests/unit/test_ifc_mcp.py` for the installation
matrix and compare the topic map with the BCF manifest.

## Reviewed DXF pricing

[Price a schedule](README.md#price-reviewed-dxf-quantities) with `cli/price_takeoff.py`.
The CLI verifies both DXFs with `verified_source_drawings` before passing the review
to `core/priced_takeoff.py`. The v1 book, explicit mapping and date lookup live in
`core/price_book.py`. Preserve separate measurements, reviewer corrections, monetary
allowances and unpriced rows. Use the same rate date and percentages on replay.
Run `python -m pytest -k "takeoff or price or workbook or rfi" --no-cov`.
Use [the fictional office prices](tests/fixtures/revision/pricing/office-book.json)
for tests. Keep real quotes out of the repository.

For [estimate handoffs](README.md#send-an-estimate-for-review), `cli/estimate_packet.py`
replays selected quotes from the pinned ZIP. The independent check needs the original
book and map. Keep Office dependencies optional and document bytes reproducible.
Use `tests/unit/test_estimate_workbook.py` and a second reader to check cached amounts,
page links, editable questions and withheld totals. Keep renderer versions fixed on reissue.

## Quantity ZIP integrity

`core/packet_manifest.py` defines the v1 inventory. `cli/packet.py` checks the archive before replay and publishes with an exclusive link. Keep the browser PDF reader in `web/frontend/src/lib/pdfChangePacket.js` aligned with the canonical UTF-8 JSON, sorted keys and members, compact separators and one final LF. DXF receipts use the Python reader. Check `python -m pytest tests/unit/test_packet_manifest.py tests/unit/test_pdf_quantity_change.py -k manifest` and the seeded DXF recipient and PDF slab Playwright journeys. [Handoff commands](README.md#check-every-file-in-a-quantity-packet)

## Commands

For image-enabled installs, follow [the Pillow build instructions](README.md#install-the-patched-image-dependency). Run `python scripts/verify_pillow.py` in the installed environment and `make security` in the developer environment. OSV can audit the pinned upstream version before it appears on PyPI. When replacing the temporary source pin with a patched release, update the installer, the provenance check and the version tests together and repeat the Linux, Windows, workstation and PDF trials.

```bash
# Install (editable + dev deps + pre-commit hooks)
pip install -r web/backend/requirements-pillow.txt -e ".[dev]" && pre-commit install

# Run all quality checks (lint → format → typecheck → tests → smoke)
make check

# Individual checks
make lint          # check first-party Python across the repository
make format        # format first-party code and documentation examples
make typecheck     # mypy src/
make test          # pytest -v
make test-cov      # pytest --cov=cad_dxf_agent --cov-report=term-missing -v
make smoke         # python scripts/smoke_test.py (full pipeline, uses mock provider)
make security      # bandit -r src/ -ll && pip-audit

# Run single test
pytest tests/unit/test_validators.py -v
pytest tests/unit/test_validators.py::TestProtectedLayerBlocking::test_blocks_edit_on_protected_layer -v

# Eval scorecard (intent classification accuracy)
make scorecard          # pytest evaluation cases
python scripts/run_eval.py  # standalone exact-family scorecard

# Launch desktop app (requires PySide6: pip install -e ".[gui]")
make run           # python -m cad_dxf_agent.app

# Run deterministic analysis against a sample DXF
cad-analyze health tests/fixtures/revision/clean/master.dxf --json
```

For a drawing review, use `cad-analyze manifest` to identify the source sheet.
Pair the original and revised pages or layouts with `cad-analyze match-sheets` before comparing them. [Sheet matching](README.md#match-sheets-across-drawing-revisions)

In `core/review_measure.py`, the workstation passes JSON text to `document_calibration_json`.
The CLI and MCP worker pass local files to `document_calibration`. Both check the encoded
size, source hash and every page through the same validator. Keep file access out of the
JSON parser. In the sidebar, `pdf_import_scope` records conversion limits. A fully
converted PDF can have no scope warning.

The browser's **Source PDF** view uses PDFium to show the selected original page. Calibrate a viewport and export straight lengths, multi-leg routes and areas with openings. Reopen saved quantities with **Open measurement** and the full calibration, or use `review-pdf-measurement` in the CLI. Both can export a verified sheet and detail. **Compare PDF quantities** in the library replays both original drawings and full calibrations, and exports the same change JSON, CSV and portable review ZIP as the CLI. The ZIP includes both original drawings, full calibrations and marked sheets. **Imported geometry**
shows the working DXF. Check `cad-analyze inspect-import` for omitted paths. Check model
units before exporting a DXF takeoff. Use `cad-analyze compare-takeoff` to review signed quantity changes in a common physical unit. Use `cad-analyze review-takeoff` to record a decision or export a row as before/after PDF highlights with the original DXFs. For PDF lengths, use a reviewer-confirmed viewport
and known dimension. [PDF measurement](README.md#measure-a-length-on-a-scaled-pdf-detail)

Follow the repository workflow for Beads planning, feature branches and module sweeps.
[Agent instructions](AGENTS.md#working-on-a-module)

The browser app runs locally or on infrastructure supplied by the operator.
Run `docker compose up --build` from the checkout for the compiled single-user browser and persistent drawing library at `http://localhost:3000`. Use the two-terminal source quickstart for frontend dependencies, the loopback backend,
and the paired local auth flags. Set `CAD_LOCAL_LIBRARY_DIR` to keep local library uploads and working DXFs across restarts. Without it, the library lasts for the backend process. [Local browser](README.md#run-the-browser-app-locally)

To verify the browser first run, choose **Open example office plan** and send **Summarize this drawing**. The packaged issued plan contains six entities and encloses 600 square feet.

For a private workstation on another machine, use the documented SSH tunnel. `CAD_BROWSER_PORT` sets the Compose host port. Verify the published address stays on loopback and that a restored library can open beside the primary one. [Personal remote access](README.md#use-your-workstation-over-ssh)

Shared hosting requires operator-managed Firebase Auth, Firestore and a Google Cloud Storage bucket. A provider-issued HTTPS hostname works. [Shared hosting](README.md#host-the-browser-app-for-a-team)

```bash
# Revision CLI
cad-revision diff master.dxf revision.dxf --output-dir ./out
cad-revision bundle master.dxf revision.dxf --output-dir ./bundle --approve-all

# Build desktop executable
make build
```

### Choosing an edit planner

The default `mock` planner runs offline. For a model-backed edit, set
`CAD_LLM_PROVIDER=chat-completions`, `CAD_LLM_BASE_URL`, and `CAD_LLM_MODEL` on
the desktop or API process. The base URL must be reachable from that process.
An endpoint on the host needs a host-reachable address when the API runs in Docker.
Review the proposed operations before applying them. [Local model setup](README.md#plan-edits-with-a-local-model)

For [Stop](README.md#stop-a-pending-edit), see `_planning_lock` in
`web/backend/main.py` and `run_planner` in `llm/planner.py`. The request UUID
identifies one pending edit, including its wait for the session lock.
Keep cancellation outside that lock. Retain the in-flight provider slot
until the worker exits and ignore its late response.

Use a Python `PlannerProvider` plugin for a different protocol. The planner loads
the configured plugin when a request needs it. Explicit commands on known handles
can run locally even if the plugin is unavailable. [Custom provider contract](README.md#write-a-custom-provider)

## Architecture

### Request Flow

```
User Prompt
  → ObjectiveClassifier (2-axis: RequestClass × ObjectiveTag)
  → StrategyRegistry (maps classification → StagePipelineDefinition)
  → StageExecutor (runs ordered stages: deterministic + LLM)
  → ResponseBuilder (PlatformResponse envelope)
```

For **edit requests**, the stage pipeline includes the original edit flow:

```
Planner → ChangeSet → Validator → Preview → EditEngine → Save-As DXF
                                                       ↘ RevisionNotes
```

For **analysis requests** (compliance, health, takeoff, summary, RFI), the pipeline runs deterministic extractors without the edit flow.

### Two-Axis Intent Classification

Every prompt is classified on two independent axes:

1. **RequestClass** — *what* the user wants done: `edit`, `analyze`, `compare`, `query`, `generate`
2. **ObjectiveTag** — *why* they want it: `compliance`, `coordination`, `documentation`, `estimation`, `quality`, `general`

The `StrategyRegistry` maps each (RequestClass, ObjectiveTag) pair to a `StagePipelineDefinition` — an ordered list of `StageHandler` implementations. This replaces the original one-shot planner model with composable multi-stage pipelines.

### Agent-Mode (Tool-Use Loop)

Agent mode is a provider-agnostic tool-use loop. The bundled real backend
(Vertex `AgentProvider`) was removed; `MockAgentProvider` (`llm/agent_provider.py`)
exercises the loop offline. A custom provider can drive it via the
same `ToolExecutor` + tool definitions:

1. Sends prompt + drawing context + tool definitions to the LLM provider
2. The provider returns tool calls (query tools: list entities, find by layer; edit tools: move, delete, add)
3. `ToolExecutor` (`llm/tool_executor.py`) dispatches each call, enforcing protected-layer rules at the executor level
4. Results feed back to the provider for the next iteration (max 10 turns)
5. Final ChangeSet extracted from accumulated tool calls

Tool definitions in `llm/tool_definitions.py` — 20+ tools split into query (read-only) and edit (state-changing) categories.

### Core Pipeline Steps

1. **dxf_reader** loads DXF via `ezdxf` into a `DrawingContext` (Pydantic model with `EntityRef` list)
2. **semantic_model** builds a JSON-serializable context summary; `build_enriched_context()` adds family detection, primitive extraction, and zone data
3. **objective_classifier** classifies prompt intent on 2 axes → `ObjectiveClassification`
4. **strategy_registry** selects a `StagePipelineDefinition` for the classification
5. **stage_executor** runs each stage handler in order, with `StageGate` checkpoints between stages
6. For edit pipelines: **validators** check ops against `RuleConfig`, **edit_engine** applies to working copy, **revision_notes** adds deterministic notes
7. **response_builder** wraps outputs in `PlatformResponse` envelope (includes `TaskFamily`, `ResponseType`, `RiskLevel`, `AuditMetadata`)
8. **dxf_writer** saves to a new file path (original untouched)

### Key Architectural Rules

- **LLM never touches DXF directly** (see `000-docs/005-AT-ADEC-llm-plans-not-dxf.md`). It returns structured `EditOperation` objects with `OpType` enum: `move_entity`, `edit_text`, `delete_entity`, `add_block`, `rotate_entity`, `copy_entity`, `scale_entity`, `mirror_entity`, `add_line`, `add_polyline`, `add_circle`, `add_arc`, `add_text`. Invalid/unsupported ops reject the entire changeset.
- **Protected layers** (TITLE, TITLEBLOCK, SEAL, REVISION) cannot be edited. Enforced at both validator and ToolExecutor levels.
- **Revision notes are deterministic** — generated from operation metadata, never from freeform LLM output.
- **Supported entity types** are defined canonically by `EntityType` in `models/cad_schema.py`: LINE, LWPOLYLINE, TEXT, MTEXT, INSERT, CIRCLE, ARC, DIMENSION, HATCH, SPLINE, POLYLINE, ELLIPSE, SOLID, and LEADER. Types outside that enum are recorded and skipped during load; do not maintain a shorter hand-copied subset here.
- **Response contracts** — every API response wraps in `PlatformResponse` with `TaskFamily` (11 categories), `ResponseType` (7 kinds), and `AuditMetadata` for traceability.

### Read-only IFC4 inventory

`cad-analyze ifc-inventory` calls `bim.inventory.inventory` with one file.
The CLI checks the typed report before publishing a new JSON file. Only the
isolated `bim/inventory_worker.py` process loads IfcOpenShell. Keep the input
hash bound to the bytes sent to that worker. Placement matrices use project
units and the reported origin uses local metres. Preserve review reasons
when consuming a row. [Limits and fixture walkthrough](README.md#inspect-an-ifc4-project)

Install with `python -m pip install ".[dev,bim]"` and run
`python -m pytest -k "ifc or bcf" --no-cov`. The installed wheel matrix in
`.github/workflows/ifc-example.yml` also exercises the base installation.

`ifc-federate` reuses the inventory worker to transform Body vertices in
metres. The parent checks the ordered alignment preview and uses a 3D
spatial index for candidate selection. Preserve null totals on review.
[Federation walkthrough](README.md#align-two-ifc4-models-and-screen-their-bounding-boxes)

For `ifc-clashes`, install `python -m pip install ".[dev,bim-solids]"`.
`bim/solids.py` checks the reviewed frame and verifies candidate coverage.
`bim/solid_worker.py` loads native closed solids and measures overlap and
distance in isolation. Use the two native box corners for the six XYZ
bounds, including the tolerance gap. OCCT 8 returns a named object from
`Bnd_Box.Get()`. Check the nonzero gap and open bounds in `test_ifc_solids.py`.
Run `python -m pytest -k "ifc or bcf" --no-cov`.
[Solid evidence and contact policy](README.md#check-ifc4-solids-and-required-clearance)

`bim/bcf.py` creates BCF XML 2.1 topics only from confirmed solid results.
The pair determines topic identity. The camera and selection determine
the viewpoint ID. Replay rebuilds the files without extracting supplied
archive paths. Run `python -m pytest tests/unit/test_ifc_bcf.py` with
the solids extra. Set `BCF_SCHEMA_DIR` to the buildingSMART `Schemas`
directory and install `lxml` for XSD validation. The IFC workflow pins
the 2.1 schema revision for Linux and Windows.

The [IFC workstation](README.md#review-ifc4-models-in-the-workstation) uses
`web/backend/ifc.py` and `bim/review.py`. Keep requests temporary and
independent of DXF sessions. Preserve the exact JSON bytes on download.
`cad-analyze ifc-review` reruns the recorded solid policy and alignment on both
sources. With `--verify-bcf`, validate the original delivery against that
same replay before publishing JSON. Decision history travels separately
from the BCF measurement record.
Run `python -m pytest tests/unit/test_ifc_review.py tests/web/test_ifc_coordination.py --no-cov`
in an environment with the development, web and BIM solids extras.

### Source Layout

```
src/cad_dxf_agent/
  models/              # Pydantic schemas
    cad_schema         #   DrawingContext, EntityRef, LayerInfo, BlockInfo
    ops_schema         #   EditOperation, OpType enum, ChangeSet
    objective_schema   #   RequestClass, ObjectiveTag, ObjectiveClassification
    response_schema    #   PlatformResponse, TaskFamily, ResponseType, RiskLevel
    compliance_schema  #   ComplianceProfile, ComplianceFinding
    takeoff_schema     #   TakeoffResult, quantity extraction models
    health_schema      #   HealthReport, quality metrics
    zone_schema        #   Zone, room/area detection models
    document_schema    #   UserDocument metadata for persistence
    config_schema      #   RuleConfig, ValidationResult
    ...                #   + comparison, region, qna, precision, rfi, stats, etc.

  core/                # DXF I/O, validation, editing, platform services
    dxf_reader         #   Load DXF → DrawingContext
    dxf_writer         #   Save working copy to new path
    edit_engine        #   Apply validated ops to DXF
    entity_index       #   R-tree spatial index (nearest, find_in_radius)
    semantic_model     #   Drawing context → planner-ready summary
    validators         #   RuleConfig enforcement (blockers + warnings)
    preview_builder    #   Human-readable change descriptions
    revision_notes     #   Deterministic notes on AI_REV_NOTES layer
    family_detector    #   20 architectural families, 150+ signal patterns
    primitive_extractors  # Symbol detection, label extraction, layer classification
    zone_detector      #   Room outlines and straight wall faces, native or grid-joined, by layout and elevation
    compliance_rules   #   Deterministic ADA/IBC/custom compliance checker
    takeoff_engine     #   Automated quantity extraction
    health_checker     #   Drawing quality metrics
    drawing_summarizer #   Structured narrative summaries
    rfi_generator      #   Request For Information generation
    session_store      #   ABC + InMemory + GCS (2h TTL ephemeral sessions)
    document_store     #   ABC + InMemory + GCS (persistent user documents)
    edit_history       #   Undo/redo + named snapshots
    comparison/        #   Revision diff engine (alignment, matching, changelog, bundle, overlay)

  llm/                 # intent classification, planning, agent loop
    planner            #   Orchestrator: prompt → ChangeSet; loads built-in + BYO providers
    providers          #   PlannerProvider ABC (the bring-your-own seam)
    chat_provider      #   Compatible chat endpoint for model-backed edits
    mock_provider      #   Keyword-matching (offline / CI / default)
    agent_provider     #   MockAgentProvider — offline tool-use loop
    tool_executor      #   Dispatches 20+ tools with safety enforcement
    tool_definitions   #   Query + edit tool schemas (function-calling format)
    objective_classifier  # 2-axis intent classification
    strategy_registry  #   (RequestClass, ObjectiveTag) → StagePipelineDefinition
    stage_executor     #   Runs ordered stage handlers with gate checkpoints
    stage_handlers/    #   analyze, summarize, compliance, health, detect_zones
    response_builder   #   Builds PlatformResponse envelopes
    intent_router      #   Routes prompts to intent families
    capability_registry   # Declares tool capabilities per RequestClass
    prompt_templates   #   System prompts + AGENT_SYSTEM_PROMPT

  cli/                 # Revision CLI (cad-revision diff/align/apply/bundle/explain)
  ui/                  # PySide6 desktop shell (MainWindow, pipeline_worker)
  settings.py          # Env-based config (all CAD_* prefixed)
  app.py               # Desktop entry point
  otel.py              # OpenTelemetry bootstrap

web/
  backend/             # FastAPI web backend
    main.py            #   App + 20+ endpoints (upload, plan, apply, compare, documents)
    api_v1.py          #   /api/v1 router
    session.py         #   SessionManager for ephemeral work
    auth.py            #   Firebase auth validation
  frontend/            # React + Vite SPA (local or self-hosted)
```

### Tool Function Architecture (EPIC-CAD-31)

Tool schemas exist in two coexisting representations in `llm/tool_definitions.py`:
1. **Dict-based schemas** — hand-written function-call schema dicts (canonical, used at runtime)
2. **Typed Python functions** — `_fn` stub functions with type hints and docstrings for ADK-pattern schema generation

Both are kept in sync via CI tests (`test_all_tools_typed`, schema-matching assertions). The typed functions `raise NotImplementedError` — dispatch stays in `ToolExecutor`. When ADK migration happens (Phase 2+), the typed functions become the canonical source and the dicts are deleted.

`_hint_to_json_schema()` handles: primitives, `Optional`, `Literal` (→ `enum`), dataclasses (→ nested `object`), `list[X]` (→ `array`).

### Provider Pattern

`PlannerProvider` ABC in `llm/providers.py` → implement `plan(prompt, drawing_context) → ChangeSet` and a `name`. Built-in providers:
- `MockProvider` — keyword-matching (offline / CI / default)
- `MockAgentProvider` — offline mock of the tool-use loop
- `ChatCompletionsProvider` — text proposals from the configured model and API base. [Local model setup](README.md#plan-edits-with-a-local-model)

For a custom Python provider, set `CAD_LLM_PROVIDER` to a dotted import path
(`package.module:YourProvider`); `get_provider()` (`llm/planner.py`) imports and
validates it as a `PlannerProvider`. Bad specs raise; bare unknown names fall
back to mock.

## Configuration

All settings via environment variables (`.env` file, `.gitignore`d):

| Variable | Default | Purpose |
|----------|---------|---------|
| `CAD_LLM_PROVIDER` | `mock` | Planner backend: `mock`, `mock-agent`, `chat-completions`, or a bring-your-own dotted path `package.module:YourProvider` |
| `CAD_GCP_PROJECT` | _(unset)_ | GCP project for generic cloud integrations (e.g. OTel `gcp-trace` exporter) |
| `CAD_PROTECTED_LAYERS` | `TITLE,TITLEBLOCK,SEAL,REVISION` | Comma-separated protected layers |
| `CAD_REVISION_NOTES_ENABLED` | `true` | Insert revision notes after edits |
| `CAD_REVISION_NOTES_LAYER` | `AI_REV_NOTES` | Layer name for revision notes |
| `CAD_WEB_DEV_MODE` | _(unset)_ | Skip Firebase auth for local backend testing |
| `CAD_ALLOWED_EMAILS` | _(unset)_ | Semicolon-separated emails allowed to auto-provision (also checks Firestore `allowlist` collection) |
| `OTEL_ENABLED` | _(unset)_ | Enable OpenTelemetry tracing (`1`, `true`, `yes`) |
| `OTEL_EXPORTER` | `console` | Span exporter: `console`, `otlp`, or `gcp-trace` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | _(unset)_ | OTLP collector endpoint (e.g., `http://localhost:4317`) |
| `CAD_AGENT_BACKEND` | `cloud_run` | Agent backend selector (`cloud_run` local pipeline; `agent_engine` reserved/unwired) |
| `CAD_AGENT_ENGINE_URL` | _(unset)_ | Remote agent-engine endpoint (reserved/unwired) |

### Observability (OpenTelemetry)

Optional tracing + metrics via `otel.py` bootstrap module. Off by default, CI-safe (no network). Each pipeline stage emits a span (e.g., `cad.load_dxf`, `cad.run_planner`, `cad.validate`). Core metrics: `cad.request.count`, `cad.request.latency_ms`, `cad.agent.turns`, `cad.tool.success`, `cad.tool.failure`. No full file paths or drawing text in span attributes. Install extras: `pip install -e ".[otel]"`.

## Testing

### Test Tiers

| Tier | Location | What |
|------|----------|------|
| Unit | `tests/unit/` | Schemas, validators, reader, writer, engine, preview, semantic model, snapshots, comparison, compliance, takeoff, zones, families |
| Integration | `tests/integration/` | Full pipeline, undo/redo, agent loop with ScriptedAgentProvider |
| Web | `tests/web/` | FastAPI backend endpoints (TestClient), document library, session management |
| Eval | `tests/eval/` | Intent classification accuracy scorecard |
| E2E | `tests/e2e/` | End-to-end tests with real DXF files |
| Benchmark | `tests/benchmark/` | Performance micro-benchmarks (pytest-benchmark) |
| GUI | `tests/gui/` | PySide6 UI tests (require `QT_QPA_PLATFORM=offscreen`) |
| Property | `tests/property/` | Fuzz/property tests (randomized, bounded runtime) |
| Smoke | `tests/smoke/` + `scripts/smoke_test.py` | End-to-end pipeline via mock planner |

Use `pytest --collect-only -q` for the installed environment’s current inventory.

### LLM Testing Patterns

- **ScriptedAgentProvider** (`tests/helpers/scripted_provider.py`): replay canned tool-call sequences through the real `ToolExecutor`. Industry "fake backend" pattern — tests behavior, not implementation.
- **Golden trajectories** (`tests/fixtures/trajectories/*.json`): JSON files documenting correct agent behavior per prompt type (Google ADK pattern). 5 trajectories: move, delete, edit_text, add_block, protected_layer_reject.
- **Snapshot tests** (`tests/unit/test_changeset_snapshot.py`): syrupy snapshots catch accidental ChangeSet structure changes when prompts evolve. Run `--snapshot-update` to accept intentional changes.

### Test Helpers

- `tests/helpers/dxf_factory.py` — programmatic DXF builders (structural drawings with 200+ entities, minimal, empty). No stored DXF files.
- `tests/helpers/changeset_factory.py` — one-liner `make_move()`, `make_delete()`, `make_edit_text()`, `make_add_block()` builders.
- `tests/conftest.py` — `sample_dxf`, `sample_context`, `rule_config` fixtures.

### Running Tests

```bash
make test              # All tests
make test-unit         # Unit tests only
make test-integration  # Integration tests only
make test-web          # Web backend API tests only
make test-e2e          # E2E tests (need scripts/download_e2e_fixtures.sh first)
make test-cov          # All tests with coverage report
make scorecard         # pytest evaluation cases
```

- Pytest markers: `@pytest.mark.smoke`, `@pytest.mark.slow`, `@pytest.mark.integration`, `@pytest.mark.web`, `@pytest.mark.e2e`, `@pytest.mark.benchmark`, `@pytest.mark.property`, `@pytest.mark.gui`
- Coverage threshold: 65% (`fail_under` in pyproject.toml)

## CI

GitHub Actions on push/PR to main: lint, format check, mypy, tests (matrix: ubuntu, Python 3.11+3.12), the vendored audit-harness gate (verify + escape-scan), and benchmarks on main only. Security: bandit + pip-audit. Pre-commit hooks enforce ruff, trailing whitespace, no `.env` commits, no direct commits to main.

## Commit & PR Conventions

Use a conventional commit subject and explain the effect on users, the reason for the change, and how it was verified. Include a `Bead:` trailer with the actual issue ID and an `Epic:` trailer for work in an epic.

Use the repository PR template. Include the Beads reference, the commands a reviewer can run, the observed results, and any checks still outstanding. [PR template](.github/PULL_REQUEST_TEMPLATE.md) · [Module workflow](AGENTS.md#working-on-a-module)

For earlier engineering decisions, see the [project documentation index](000-docs/000-INDEX.md).

### Epic Registry

This is a historical reference. Use the [coordination plan](#coordination-plan) and live Beads records for current work.

| Epic | Bead | Title | Phase | Status |
|------|------|-------|-------|--------|
| EPIC-CAD-01 | cad-uns | Capability Audit + Architecture Baseline | 1 | Done |
| EPIC-CAD-02 | cad-d9a | Core Contracts + Routing Foundation | 1 | Done |
| EPIC-CAD-03 | cad-wd2 | Selection + Markup Interpretation Foundation | 1 | Done |
| EPIC-CAD-04 | cad-grx | Region Q&A Vertical Slice | 2 | Done |
| EPIC-CAD-05 | cad-ccd | Repeated-Condition Detection | 2 | Done |
| EPIC-CAD-06 | cad-3e4 | Compare + Diff Service Hardening | 2 | Done |
| ARCH-REVIEW-01 | cad-sfw | Post-EPIC-06 Architecture Review | — | Done |
| EPIC-CAD-07 | cad-9ug | Structured Edit Planning | 3 | Done |
| EPIC-CAD-08 | cad-6zz | Preview + Apply Workflow | 3 | Done |
| EPIC-CAD-09 | cad-ady | Design Operations Workflow Pack | 4 | Done |
| EPIC-CAD-10 | cad-8p2 | Construction Drawing Workflow Pack | 4 | Done |
| EPIC-CAD-11 | cad-36p | Session Durability + Scale Readiness | 5 | Done |
| EPIC-CAD-12 | cad-m7d | Evaluation Harness + Quality Governance | 5 | Done |
| EPIC-CAD-13 | cad-dxf-agent-lk9 | Objective Intelligence | 6 | Done |
| EPIC-CAD-14 | cad-dxf-agent-bmw | Professional Precision Controls | 6 | Done |
| EPIC-CAD-15 | cad-dxf-agent-aqw | Document Persistence | 6 | Done |
| EPIC-CAD-16 | cad-dxf-agent-5ds | Drafting Vocabulary Foundation | 7 | Done |
| EPIC-CAD-17 | cad-dxf-agent-ofi | Entity Creation Pipeline | 7 | Done |
| EPIC-CAD-18 | cad-dxf-agent-omx | Scale + Entity Cap | 7 | Done |
| EPIC-CAD-19 | cad-dxf-agent-xz4 | Drawing Health Report | 8 | Done |
| EPIC-CAD-20 | cad-dxf-agent-50c | Intelligent Batch Operations | 8 | Done |
| EPIC-CAD-21 | cad-dxf-agent-ons | Compliance Validation Engine | 8 | Done |
| EPIC-CAD-22 | cad-dxf-agent-76v | Cross-Drawing Consistency Checker | 8 | Done |
| EPIC-CAD-23 | cad-dxf-agent-bqt | Automated Takeoff Engine | 8 | Done |
| EPIC-CAD-24 | cad-dxf-agent-a6b | Plain-English Drawing Summary | 8 | Done |
| EPIC-CAD-25 | cad-dxf-agent-owv | RFI Generator | 8 | Done |
| EPIC-CAD-26 | cad-dxf-agent-4xc | Revision Summary Report | 8 | Done |
| EPIC-CAD-27 | cad-dxf-agent-xvs | Session Undo/Redo + Snapshots | 8 | Done |
| EPIC-CAD-29 | cad-dxf-agent-9cd | Agent-Mode API v1 | 8 | Done |
| EPIC-CAD-30 | cad-dxf-agent-qvf | User Accounts, Workspaces & Persistent Work Progress | 9 | Done |
| EPIC-CAD-31 | cad-dxf-agent-ees | System Design Pattern Adoption | — | Phase 0+1 Done; Phase 2+ (Vertex Agent Engine) superseded by EPIC-CAD-32 |
| EPIC-CAD-32 | cad-dxf-agent-jvc | Bring-Your-Own-Provider LLM Backend (provider-agnostic loader; bundled Gemini/Vertex providers removed) | — | Done |

### EPIC-CAD-32 Bring-Your-Own-Provider LLM Backend

Pivoted the planner off any bundled LLM vendor onto a bring-your-own model.

- **`get_provider()` (`llm/planner.py`)** loads any `PlannerProvider` from a dotted import path — `CAD_LLM_PROVIDER=package.module:YourProvider` — imported and validated when the planner resolves the provider. Invalid import specs raise an error. Unrecognized bare names fall back to mock. (#178, bead `cad-dxf-agent-jvc`)
- **Bundled Gemini/Vertex providers removed** — `gemini_provider`, `gemini_key_provider`, `proxy_client`, `vision_describer`, the Vertex `AgentProvider`, their settings/extras/tests, the `tests/live/` suite, and the `live-test` CI job (−4,225 lines). (#179, bead `cad-dxf-agent-udo`)
- **Kept (provider-agnostic):** `MockProvider`, `MockAgentProvider`, and the `ToolExecutor` + `tool_definitions` + `capability_registry` tool-use scaffolding — load-bearing for entity creation + the web backend, and reusable by a BYO provider for agent-style tool use.
- This epic introduced Python plugins. The current planner also includes the chat endpoint adapter described above.

### EPIC-CAD-31 Review Outcome

> **Superseded (2026-06-14) by EPIC-CAD-32:** Phase 2+ targeted Vertex AI Agent Engine. The bundled Gemini/Vertex providers were removed (#179), so the Agent Engine path, the `CAD_AGENT_BACKEND=agent_engine` flag, and the "tools as Cloud Run endpoints" plan below are historical. Findings retained for historical reference.

A 12-specialist engineer review (ADK, security, database, performance, backend architecture, Python, cloud, DevOps, testing, architecture review, DX, observability) evaluated the EPIC-CAD-31 rollout plan. Key findings:

- **Decision:** Phase 0+1 shipped, Phase 2+ deferred until user growth demands it.
- **Critical finding:** Tools cannot run inside Agent Engine (ezdxf C library, R-tree, local file I/O). When ready, adopt the HTTP-Client FunctionTool pattern (tools as Cloud Run endpoints).
- **Pre-existing bugs fixed:** V1 API had zero rate limiting (now 60 req/min per IP), `CAD_WEB_DEV_MODE` parsing was inconsistent across auth/lifespan (now `is_dev_mode()` helper), `SessionManager.get_by_id()` bypassed ownership (now private `_get_by_id_internal()`).
- **Dead code removed:** `from __future__ import annotations` in tool_definitions (latent `get_type_hints()` bug), dead `Point2D` dataclass (name collision), dead `pname == "return"` guard, loop-body imports in agent_provider.
- **Foundation completed:** All 23 tools have typed function stubs with schema sync tests, `_hint_to_json_schema()` handles Literal/dataclass/list types, drift detection extended (6 checks), OTel metrics baseline added.
- **`CAD_AGENT_BACKEND` feature flag** exists (`cloud_run` default) but Agent Engine routing is not wired — just the config plumbing for future use.
- **Reference materials** for Phase 2 resumption preserved in `memory/reference_*.md`.
