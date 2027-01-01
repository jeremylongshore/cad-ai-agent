# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Security

- The PDF ruler and saved measurement review now parse calibration JSON through a dedicated in-memory reader. CLI measurements still accept local calibration files.

- Builds from Git source archives now keep the project's own ignore files. Parent folders can no longer supply ignore rules that hide sample drawings or end up in the source package.

- Reject stale Pillow imports and changed image modules even when the package metadata reports the patched build. Both API images now check the runtime installation during the build.

- Verify the same Pillow source archive in pip and uv-created environments. If the installer omitted the source digest, the verifier now explains how to reinstall Pillow alone and check it again.

- Image-enabled builds require a Pillow version newer than 13.0.0 for CVE-2026-137940. The supplied installation commands build the upstream ImageMath fix from a hash-checked source archive. Rebuild existing installations to pick up the fix. Contributor setup, plugin PDF instructions and missing dependency messages now point to the same verified build.

### Added

- Local MCP review supports clients using the 2026-07-28 protocol alongside the 2025-11-25 handshake. A trusted host can now return a drawing export confirmation in a follow-up request. It must match the original report and arrive within the original approval window.

- Radius and diameter dimensions linked to planar DXF arcs now follow moves, scaling and rotation. Review shows the original arc limits. A changed sweep or an arrow outside the arc stops regeneration.

- Plan and verify native revision rows from the desktop toolbar. Compare the planned and returned cells side by side and reopen saved plans and checks from the workstation or CLI.

- Plan a native revision row in the workstation, check a returned DXF, and reopen saved plans and results from the browser or CLI. The original drawing, history and library stay unchanged.

- Plan a native revision row in the CLI and [check a separate DXF returned from CAD](README.md#check-a-native-revision-row-returned-from-cad). The check maps the actual header order and rejects a wrong field, changed history or stale table graphics. Replay the saved result with both drawings and the reviewed plan digest.

- Issue a revision in a supported empty frame from the browser, desktop or CLI. Review four positions before approval, then use the new text handles in the receipt to check the issued DXF.

- Find stale text in a native table’s second value grid, even when the drawing
  block matches. Version 4 reports identify the linked object and affected
  cells in the browser, desktop and CLI. Older snapshots keep their original checks.

- Inspect native table formatting and stored values in the desktop, browser
  and CLI. Version 3 reports distinguish supported uppercase text from
  conflicting labels and numeric zero from an empty numeric cell. Archived
  versions 1 and 2 retain their original comparison rules.

- Native revision table review now checks the actual table layer, drawing
  block labels and supported cached text. Find missing, duplicated and
  conflicting labels by cell address in the desktop, browser and CLI.
  Version 2 reports include the checks. Version 1 reports still replay.

- Inspect native ACAD_TABLE cells in the desktop, browser and CLI. Compare
  two revisions by cell address in the browser or CLI, then verify the saved
  comparison against both DXFs. Native tables remain read-only.

- Reviewers can now detect a complete ruled revision grid in the browser,
  desktop and CLI (`revision-table --detect-grid`). Issue a reviewed row
  in schedules with 1–100 data rows and wider columns. The writer checks
  all existing and blank rows before updating four native text values.

- Linear, aligned and ordinate dimensions can follow indexed edges of classic
  2D POLYLINEs. Review the picked vertex before approval and verify both
  edge handles in the delivered drawing. Same-count revisions preserve
  native vertex records, segment curves and widths.

- [Review linked polyline edges](README.md#check-dimensions-before-an-edit) and regenerate linear, aligned and ordinate dimensions after editing a lightweight polyline. Fixed extension points stay in place. The saved drawing is checked against the selected edges.

- [X and Y ordinate dimensions](README.md#check-dimensions-before-an-edit) follow approved edits to linked hole centers and LINE endpoints. The review shows the new reading and printed label, including fixed text.

- [Stop a pending edit](README.md#stop-a-pending-edit) in the workstation and submit another request on the same drawing. A late model reply cannot replace the new proposal.
- [Replay manual scan reviews](tests/fixtures/revision/README.md#measure-manual-scan-review) against independent model corners. Catch a consistent fit on the wrong detail and report retries, clicks and elapsed time by project.
- Capture individual chat attempts privately during evaluation. Replay estimated charges using dated model rates, cache discounts and retries, then check whether a full round of corrections fits a trial budget.
- Score offline edit trials against independently prepared DXFs. Check exact handles, recorded approvals and untouched geometry, then reproduce the result from a private receipt.
- Share a DXF or calibrated PDF project check as a ZIP with the source and an offline overlay. Use `review-engineering` to replay it and compare a second calculation while preserving the original findings.
- Trace a route through selected DXF rooms and opening midpoints to a designated exit. Reopen each segment and obstacle detour with `measure-dxf --verify`. The proximity screen now requires review even when a door or window block is nearby.

- Measure selected DXF clear spans, projected and 3D route lengths, and net-area ratios with `cad-analyze measure-dxf`. Replay the trace and optional project limits against the original drawing. Unresolved geometry returns a review reason and no value.

- Compare a recalculated PDF quantity with versioned project limits using `review-pdf-measurement --rules`. Replay each finding with the original sheet, calibration, trace and rule file. Missing review evidence and regulatory provisions require review.

- Verify an issued BCF and the coordinator’s review together with `cad-analyze ifc-review --verify-bcf`. The original models are checked using the saved placement and clearance policy before any reviewed JSON is written.

- Review selected IFC4 models with local MCP clients. The host enables confirmed solid checks for a specific alignment. For DXF edits and quantity packets, a separate host approval can authorize one new file.

- Inspect selected DXF and PDF files with the optional local `cad-mcp` server. Compare quantities and sheets, measure calibrated PDF geometry and preview a marked edit with source digests and read-only session IDs.

- Export an editable review memo and linked cost workbook. Send both with the original drawings and highlighted PDF in an estimate ZIP, then check the sender’s digest, quantities and costs offline with `cad-analyze review-estimate`.

- Price reviewed DXF quantities offline with `cad-analyze price-takeoff`. Use a dated local price book and a schedule-specific map, inspect unpriced rows and replay the JSON estimate against the original drawings or a quantity ZIP.

- Review IFC4 models in the optional BIM workstation. Inspect source elements, confirm placement, check solids, record decisions and reopen the review with `cad-analyze ifc-review`. Export verified BCF viewpoints for unambiguous issues.

- Set a USD ceiling for one Chat Completions edit across retries and validation corrections. The workstation shows the amount reserved or accounted for under the configured token rates. The endpoint must enforce the billable input limit.

- Share confirmed IFC4 violations as BCF 2.1 topics. Open the selected pair in a viewer and replay the delivered viewpoints and measurements against the original models with `ifc-clashes --verify-bcf`.

- Check reviewed IFC4 solids for penetration, containment, contact and clearance with `cad-analyze ifc-clashes`. Inspect volume, distance and witness points, including ducts routed through openings.

- Preview a shared frame or rigid transform between two IFC4 models with `cad-analyze ifc-federate`. Confirm the alignment to list bounding-box candidates and identify elements missing from the screen.

- Inspect a local IFC4 project with `cad-analyze ifc-inventory`. Find each element by model hash and GlobalId, check its storey, properties and placement in metres, and see which records need review.

- Run `cad-analyze ifc-example` with the optional BIM extra to verify a 400 mm duct penetration and its cleared revision. Export the three bundled IFC4 models and a source-linked JSON report for independent inspection.

- Documented how to transfer the released DXF CLI and its Python dependencies to a disconnected workstation and verify the installation with the bundled office plans.

- Open a quantity review packet’s offline table to jump from a schedule row to its before and after drawing pages. The reviewed CSV includes the same source references.

- Include a file manifest in DXF and PDF quantity review ZIPs from the workstation or CLI. Recipients can check every attachment and still replay older reviews. Use `--require-manifest` when a sender promised an inventory.

- Check nested DXF references in the workstation or with `cad-analyze xrefs`. Reopen the report after relocating a drawing set to verify original hashes, repeated placements and unresolved links. Choose **View and measure paths** or `--geometry` to inspect linked paths, compare two drawing sets and verify length changes. Incomplete layouts retain measured subtotals and withhold deltas.

- Issue a title-block revision with the reviewed host and its referenced DXFs. Reopen the stamped set or verify the full packet against the original set. Incomplete references and changed inputs stop publication.

- Save a reviewed DXF drawing set in Documents. Reopen its original or approved host revision and deliver a verified ZIP with the required sidecars. The installed CLI can create a set from a directory and reopen it after relocation.

- Approve a title-block row in the browser or desktop and save both DXFs, the reviewed preview and the receipt in one ZIP. The browser also supports the verified output of a comparison run and identifies partial deliveries.

- Issue an approved revision on an existing two-row DXF text grid. The CLI checks headers, ruling lines and both rows before filling three TEXT cells and one MTEXT description. The original sheet and earlier entries stay intact.

- Issue one approved row on the three-row ISSUE_BOX template with `cad-analyze issue-revision`. Reopen a new DXF alongside its preview and receipt. An exact retry verifies the earlier delivery without adding another revision.

- Preview a title-block revision on a specific DXF sheet in the workstation or with `cad-analyze revision-table`. Reuse checked field mappings, inspect occupied rows and replay a saved proposal without changing the drawing.

- Review selected dimensions on desktop and preview revision changes with `cad-revision dry-run --dimensions`. Save a dimension receipt in desktop or browser and check the delivered DXF against its source with `cad-analyze dimensions --issued`.

- Review native dimension links before an edit. The workstation flags affected annotations, detached dimensions and manual labels. Replay the report with `cad-analyze dimensions` or check explicit endpoint choices.

- Update linked angles, radii and diameters during approved edits and revision delivery. Review angle changes in degrees, preserve literal labels and block conflicting source records. A radius-only revision now refreshes both circular dimensions.

- Preview and regenerate native linear and aligned dimensions linked to LINE endpoints. Preserve literal labels, update measurement placeholders and verify the staged DXF before delivery. Unsafe links block affected edits.

- Flag differences between the saved style and issued dimension graphics before changing a driving line. Check arrow size, labels and linework in a separate drawing.

- Compare an original unitless DXF using a documented physical reference in the CLI or workstation. Saved reviews and CSVs retain the unit evidence for each drawing.

- Reopen a saved manual registration in the workstation or CLI to locate another comment on the same PDF page and native DXF.

- Register a scanned or unlabeled PDF comment by pairing displayed sheet points with native DXF coordinates. The workstation and CLI show the manual fit, reuse the points for target selection, and replay them when approving an edited copy.

- Select native DXF geometry under a registered PDF comment and replay the selected edit against both original files. The workstation and CLI distinguish intersecting strokes from text and block insertion points and show native layer locks.

- Locate a PDF comment in native DXF model coordinates using shared plotted labels. The workstation and CLI report the control handles, held-out error and mapped corners, and flag comments outside the supported area.

- Preview native DXF edits from PDF comments in the workstation or with `cad-analyze review-redline`. Review duplicate handles, verify the marked sheet and drawing, then approve a separate edited copy.

- Read and locate native review comments on the original PDF sheet. Export the page’s comments and highlighted bounds from the workstation or with `cad-analyze pdf-markups`.

- Export and replay versioned evidence for PDF lengths, routes and net areas with `review-pdf-measurement`. The check recalculates the quantity and detects changes to the source sheet, calibration or saved trace.

- Enter a printed dimension such as `2 400 mm` when calibrating a PDF. The browser and CLI convert it to the selected reference unit and save the normalized scale.

- Back up the running local drawing library with `cad-analyze backup-library`. The archive restores original drawings, saved edits and their history in a separate workstation. Recovered files carry the snapshot time.

- Rotate, copy, scale and mirror selected entities or native handles with exact dimensions without a model. Rotations and scales accept explicit pivots, and reflections accept a horizontal or vertical coordinate equation.

- Model-backed edit proposals now show provider-reported input and output tokens across retries and validation corrections, including how many requests supplied each count.

- Compare two revision review workflows on the same drawing pairs. The benchmark reports time saved on correctly completed jobs and shows where either workflow missed a job or made an error.

- Find DXF quantity rows by scope or the row ID printed in an issued PDF or CSV. Filter the schedule by measurement and review status, then download the complete verified spreadsheet directly from the library. Reopened rows return to Pending and retain their history.

- Open a received DXF quantity ZIP from Documents, verify its spreadsheet and source drawings, inspect both highlighted locations, and return a corrected review or RFI with the sender’s decisions intact.

- Fix false DXF quantity changes caused by rounding differently capitalized references to the same layer separately. Version 14 keeps distinct DXF layer and block names separate through measurement, review and export. Existing schedules replay using their recorded version.
- Fit the workstation upload, example drawing, saved library, viewer and chat to phone screens. Open a PDF handoff from Documents on the opening screen and return to its launch button after review.
- Open a received PDF change ZIP in the self-hosted browser with one file selection. Verify both original sheets, inspect their recorded pages and export the reconciled spreadsheet.
- Reopen a PDF quantity change ZIP directly with `cad-analyze review-pdf-change`. The CLI replays both original sheets at their recorded scales and reconciles the delivered spreadsheet before exporting the change.

- Open a received DXF quantity review ZIP directly with `cad-analyze review-takeoff`. The CLI remeasures the included drawings and checks the delivered CSV against the recorded decisions before displaying or exporting rows.

- Calibrate a PDF detail from printed feet and fractional inches in the workstation or CLI. Saved calibrations contain the normalized numeric distance and can be replayed in another unit.

- Review printed sheet labels directly on the original PDF in the workstation. Pick a region, use local OCR or type the text, and download a confirmed label for sheet matching.

- Match changed PDF sheets in the workstation using reviewed sheet-number and title files. The downloaded report retains the printed regions and source hashes for CLI replay.

- Revision benchmark reports show weighted absolute percentage error for each unit, along with the reference magnitude and comparable quantity count. Missing quantities and zero reference totals are explicit.

- Hand off a verified PDF quantity change as one ZIP from the CLI or workstation. The recipient can inspect both marked sheets and replay the spreadsheet offline from the included drawings and calibrations.

- Compare PDF takeoffs across revisions in the workstation, inspect both original pages and export or reopen a verified quantity change with a source-linked CSV.
- Reopen saved PDF takeoffs in the workstation, verify them against the original sheet and calibration, and download a marked sheet and trace detail.
- Trace multi-leg runs on original PDF sheets, correct individual bends, review each leg and export the total for CLI verification.
- Measure gross and net PDF areas in the workstation, trace and correct individual openings, and export the outlines and deductions for independent CLI verification.
- Navigate original PDF pages in the self-hosted workstation, calibrate a detail and measure a length. Download the calibration and trace for replay against the original PDF with the CLI.

- Compare calibrated PDF lengths, routes and net areas across revisions. Replay both traces against the original sheets, export the signed change to CSV, and reopen the evidence with `review-pdf-change`. The installed example includes a dimensioned slab addendum.

- Score a revision-review workflow against a pinned private corpus. Reports include per-project and per-format quantity and evidence accuracy, high-impact misses, unsupported tasks, and reviewer timing.

- Reopen a saved sheet correspondence report with its two original drawings in the workstation or with `match-sheets --resume`. Reviewed pairs and printed PDF labels survive handoff.

- Match PDF pages and DXF layouts across revisions in the workstation, resolve ambiguous pairs and download their source manifests and evidence.

- Inspect the highlighted before and after source drawings for a quantity row in the workstation, including model-space coordinates, handles and a full-size view.
- Accept, correct, reopen or raise an RFI on a measured quantity in the workstation. Save and reopen estimator decisions as portable JSON and include the reviewed amounts in the downloaded packet.
- Measure a quantity schedule from two saved library DXFs in the browser and download the original drawings, measured spreadsheet, PDF highlights and portable estimator review together.
- Measure control-defined 3D DXF splines, including rational curves, in layer totals and version 9 revision schedules. The measured takeoff is also available at `POST /api/v1/takeoff/measure`.
- Package a verified DXF quantity review with `review-takeoff --packet`. The ZIP includes both source drawings, the decision history, the full spreadsheet and indexed PDF highlights.
- Save a PDF length, route or area directly to a new UTF-8 evidence file with `--output`. The terminal still shows the quantity, and an existing report is preserved.
- Verify a saved PDF length, route or area against its original drawing and calibration with `cad-analyze review-pdf-measurement`. Export a marked sheet and enlarged detail for visual review.
- Trace a routed length through bends on a calibrated PDF with `cad-analyze measure-path-pdf`. Click the route or supply ordered vertices to export the total, individual segment lengths and source calibration.
- Include full and partial native DXF ellipses in linear takeoffs and quantity comparisons. Version 6 schedules measure the swept length in the curve’s own plane and retain the contributing handles. Saved versions 1–5 verify using their original measurement rules.
- Match a reviewed PDF sheet title to an explicit DXF `SHEET_TITLE` attribute, even when a sheet was renumbered. The sheet inventory displays native titles and the matcher flags duplicate or conflicting titles for review.

### Fixed

- The optional IFC solid worker now reads the minimum and maximum corners with Open CASCADE 8.0.1.2.0. It keeps the model tolerance when finding nearby objects. Keep the original environment to replay older reviews.

- The CLI, browser and desktop now flag a returned native revision label that moved within its cell or changed formatting, even when all four values match. The message identifies both the affected cell and the one to compare in CAD.

- Stop a title-block revision from being issued on a hidden or nonprinting layer. Native table reports now identify a plot exclusion even when every stored label matches. Desktop and browser DWG exports stop if the source or reopened drawing has this problem. Earlier native reports still replay with their original checks.

- Review and export native tables rotated in the sheet plane. Version 5 reports the angle, checks the block and cached text against the same cells and preserves earlier snapshot replay. DWG export stops when the table direction and block rotation disagree.

- Desktop and browser DWG exports now check top-level native tables before and after conversion. Conflicting labels or changed cell values stop delivery. You can still save the edited DXF, and a failed export preserves any existing desktop file.

- The workstation hides the DXF revision table on source PDFs, including vector sheets that imported without warnings.

- The revision workstation waits for saved decisions before enabling Apply. Clicking Approve All on already eligible rows could otherwise submit an outdated review and trigger a conflict.

- The CLI now checks every calibrated page against the original PDF before measuring. A calibration that points to a missing page or a changed crop stops the measurement in either client.
- Workstation sheet matching, PDF quantity changes and redline review now read structured results from isolated workers. Diagnostic messages can no longer be mistaken for a comparison or a refusal.

- Printing requests and protected revision-number changes now stop before edit planning and clear stale approvals. The offline scorecard checks exact routes and refusal behavior separately and leaves unmeasured safety and quality scores empty.

- Quantity differences now measure a closed outline drawn with separate lines and arcs. A revision that redraws it as a polyline keeps the original enclosed area as its baseline.

- Multi-row quantity review PDFs reuse each original drawing’s vector background. Large CNC drawings with repeated text now export faster.

- Install the graphics libraries required by the Linux ODA converter in the hosted API image. Builds with a supplied converter now verify native DWG export and import as the API user.

- Native DXF layer locks now protect geometry during edit review and apply. Reviewers can approve the unlocked portion of a mixed proposal.

- Quantity schedules now report the same pipe length when a revision splits the run into segments or changes drawing units at a rounding midpoint. Saved schedules replay with their recorded measurements.

- Picking a mirrored or inclined curve now follows its visible stroke and returns its world anchor and highlight bounds. The workstation displays projected top-level curves while preserving the native DXF download.

- Native edit review and click-to-focus now use world positions for mirrored and inclined entities. Arc review includes both endpoints, elevation and the plane used for its angles.

- CI and local checks now lint and format first-party Python across the repository, including workstation API, proxy and utility scripts.

- Mirror proposals, apply receipts and DXF revision notes now identify the coordinate line used for the reflection.

- The workstation rehearses a selection on the current DXF before approval. Repeated moves and label edits now show the result of the preceding step. A native edit failure identifies the blocked action.

- Native handle commands preserve quoted label text and plan compound edits in order. Negated instructions, incomplete commands and unavailable handles leave no partial edit for approval.

- A single named label rename now checks the proposed handle and replacement against the drawing. Ambiguous labels prompt for a selection, and conflicting proposals leave the drawing untouched.

- Users can keep working on other drawings while the API converts a DWG. Overlapping DWG requests share one converter per API worker, and queued exports preserve the requested revision.

- Download an edited DWG repeatedly from the workstation when the API has ODA File Converter installed. Each download uses its own output file. The setup guide now shows how to configure a custom converter installation for the desktop, CLI or API.

- Equivalent DXF floor areas in different drawing units now agree at a two-decimal rounding midpoint when neighboring floating-point values straddle it. Saved version 15 schedules retain their issued results.

- DXF revision schedules now total room areas on each floor before rounding. Subdividing a floor can change its wall length while its floor area stays unchanged. Previously issued schedules replay with their recorded totals.

- Reopen an older DXF quantity review in the workstation using the original drawing pair, including renamed copies. Source highlights, decisions and downloaded packets retain the measurement version on which the estimator signed off.

- The self-hosted Compose API now honors the configured chat model, endpoint, credentials and planner limits. The browser can review and apply edits from a model on its private Docker network.

- Activate revision decision buttons by keyboard. Enter and Space on a focused Approve or Reject button now submit the action shown on that button.

- Recover a lost revision approval or rejection without recording it twice. Delayed decisions now surface the latest review and preserve the drawing selected by the newer decision.

- Retry a revision Apply after a lost browser response and recover its original verified ZIP and receipt. API clients can bind the request to the reviewed decisions and reuse an idempotency key.

- Review and verify TEXT width factors and MTEXT wrapping widths, including no-wrap transitions and compatible column widths and gutters.

- Review inline MTEXT changes even when the wording is identical. Delivery reopens the saved DXF and checks the approved native text in each column.

- Review TEXT and MTEXT base heights independently of wording and position. Before delivery, verify approved height edits by reopening the staged DXF. The revision bundle records the measured values or a failed verification.

- Preserve DXF entity color, lineweight, transparency and linetype overrides in approved additions. Review appearance-only changes independently and report incompatible layer or dash definitions before issuing a drawing.

- Deliver added and edited native DXF ellipses in R2000 and newer drawings. Partial ellipses preserve their reviewed axes and swept endpoints after alignment and unit conversion.

- Apply approved native DXF arcs and preserve their plane, swept endpoints and signed thickness in the delivered drawing and overlay. Reordered concentric arcs and equivalent rotated, mixed-unit revisions retain their matches.

- Reopening a library DXF restores its original PNG preview. A saved edit also has its own preview after a workstation restart.

- Carry manual DXF alignment points and comparison tolerance through the CLI preview, changelog, approved drawing and revision bundle. The bundle records the alignment settings for replay.
- Apply approved native circles with their radius, center, plane and thickness in master units. Registration near coordinate zero preserves exact matches for unchanged lines.

- Manual DXF alignment rejects contradictory and non-finite control points, counts repeated pairs once, and lets workstation reviewers undo a bad pair while keeping the prior comparison.

- Mixed-unit DXF alignment now converts native revision control points and geometry to master units consistently in the CLI, workstation preview and comparison. Profile exclusion regions use the same units on both sources.

- Re-exporting the office example or the same reviewed DXF or PDF quantities now produces an identical ZIP on the same software stack. A recipient can compare the whole delivery by SHA-256.

- The quickstart links to the released Windows installer, Python wheel and tagged browser source. It identifies the v1.0.0 operator guide and the archived v0.11.0 Firebase playbook.

- Use verified native wall coordinates for room quantities. Version 13 eliminates false area changes caused by rounding an already closed wall network to the join grid.

- Preserve room area when a revised DXF splits its walls across straight open polylines and lines. Version 12 comparisons retain the contributing handles and replay earlier schedules under their original measurement rules.

- Flag self-crossing and degenerate DXF room outlines in zones, takeoff and version 11 quantity comparisons. The affected area and signed change require review. The workstation and exported source highlights identify the outline by handle.

- Signed takeoff now separates room area by model-space elevation. A gain on one floor and an equal loss on another remain visible in the workstation, spreadsheet and reviewed packet. Earlier schedules retain their original area totals.

- Keep quantities, units and measurement statuses on one line in the browser review table, including on narrow screens.

- Rotating a straight corridor now preserves its measured width and length in built-in profiles. Bent outlines, interior rings, and wall loops that close only after snapping are flagged for review.
- Built-in compliance screens compare model geometry in inches and square inches, identify the door or window used for a proximity finding, and return a review reason for unresolved scale or dimension evidence.
- Standalone takeoff with `--unit` now uses a 0.5 mm room join tolerance across DXF source units, matching signed comparisons. Equivalent imperial and metric wall gaps produce consistent room counts.
- Room detection withholds combined floor area when rooms span layouts or dense wall geometry was skipped. Select a layout through `cad-analyze zones --layout` or the zones API to inspect its rooms, units and source handles.
- The optional license-key Gemini proxy now forwards CAD tool calls through the Google Gen AI SDK. Its existing HTTP routes and nested tool arguments continue to work.
- Room labels now apply only to the enclosure containing their text anchor, and room-size estimates use consistent physical units. Version 8 recognizes walls on implicit DXF layers and identifies label evidence and conflicting labels. Earlier schedules retain their original verification rules.
- Standalone takeoff shows an unavailable total when a layer contains unmeasured paths. CSV leaves the quantity blank, and JSON preserves the measured portions and the handles that need review.
- Signed quantity comparisons now flag incomplete linear totals by source layer. Version 7 keeps an unmeasured spline or fitted polyline from appearing as a removal or zero change, and includes its source handle in the review.

## [1.0.0] - 2026-12-06

### Added

- Run a private browser workstation with Docker Compose, a SQLite drawing library, loopback access and an offline office example. Saved library drawings survive container replacement.
- Use `cad-analyze` for sheet inventories, sheet matching, import-loss reports, calibrated PDF distances and gross or net floor areas. The supplied slab demonstrates two opening deductions.
- Compare signed DXF quantities in physical units, review changes by source handle and floor elevation, and export CSV, highlighted drawings or indexed PDF review sets. Curves, sloped runs and native block arrays retain their geometry.
- Match and approve drawing revisions, record reviewer decisions and source hashes, and verify the delivered DXF against the bundle receipt. Open DXF or DWG drawings from the installed Windows editor.
- Resolve drawing coordinate systems, preserve native elevations and transform drawing points to and from WGS84. Run the separately versioned CAD analysis plugin against a pinned CLI installation.

### Changed

- Model-backed edits accept a configured chat endpoint or a custom planner. Explicit handle edits and drawing analysis work offline. Operators upgrading from 0.12 should follow the [model setup guide](https://github.com/jeremylongshore/cad-ai-agent/blob/v1.0.0/README.md#plan-edits-with-a-local-model).
- Drawing review now reports incomplete imports, ambiguous matches and failed operations. The CLI exposes the built-in ADA, IBC 2021 and residential screening profiles. Check profile, units and supported drawing family before using findings.
- Python distributions include these notes and first-party examples. Use the Git checkout for the full workstation, test fixtures and contributor tools.

### Removed

- Retired the project-operated hosted demo and its deploy jobs. Start the local workstation or configure your own authenticated hosting.
- Removed the bundled Gemini/Vertex planner implementations, their provider names and the Gemini installation extras. Update existing provider configuration before enabling model-backed edits.

### Fixed

- Report a malformed legacy viewport as an unreadable drawing and exit with status 2.
- Preserve the selected geometry, text, blocks and coordinate frames across edit approval, retries, undo and revision exports. New automatic revision notes on survey drawings stay near the geometry.
- Recover saved library drawings and edit receipts after interrupted requests. Reject stale revisions and keep reviewed source drawings unchanged.
- Preserve drawn PDF wall endpoints and viewport calibration, trace shared walls once per floor, and separate gross areas, deductions and net quantities.
- Validate clean installations on Windows and Linux, installer file associations, artifact manifests and seeded browser workflows; retain diagnostic evidence for failures.

### Security

- Hardened session paths and deletion, bounded planner use, removed embedded Firebase configuration values and updated audited web and Python dependencies.
- Removed the AGPL PDF dependency from default installation and excluded local credentials, application state and generated assets from Python packages.

[All included commits and file changes](https://github.com/jeremylongshore/cad-ai-agent/compare/v0.12.0...v1.0.0)

## [0.12.0] - 2026-04-01

### Added
- **Email/Password Sign-In**: Admin-provisioned email/password login alongside Google OAuth (#151)
- **Color-Cycle Selection Highlights**: Multi-entity selection with distinct color cycling and click-to-focus operations (#130)
- **Entity Selection UX**: Click-to-select entities in viewer, diff detection for MODIFIED and MOVED entities (#129)
- **QA Test Infrastructure**: First manual QA pass — 37 test cases covering comparison workflow, 13 issues filed (#141)

### Fixed
- **Apply Button Tooltip**: Contextual helper text explains why Apply is disabled; pending-ops message takes priority over zero-approved (#150)
- **Keyboard Navigation Scroll**: Ops list scrolls to keep focused item visible with `prefers-reduced-motion` support (#148)
- **Revision Replace Warning**: Confirmation dialog before replacing revision file mid-workflow prevents accidental progress loss (#148)
- **Approve After Reject**: Bulk approve/reject filter correctly toggles ops between states; safe `return false` default for unknown actions (#147)
- **New File Confirmation**: Browser confirm dialog prevents accidental workspace reset (#146)
- **Disabled Title Priority**: `disabledTitle` logic prioritizes pending review message over approve-first message (#150)

### Changed
- Dependencies: bumped `google-adk` requirement (#131)
- GitHub Sponsors + Buy Me a Coffee funding links added

## [0.11.0] - 2026-03-22

### Added
- **EPIC-CAD-31: System Design Pattern Adoption**: ADK-compatible tool function signatures, Shapely geometry integration, architectural drift detection CI gate (#128)
- **Cached EntityIndex**: R-tree index now cached on DrawingContext for O(1) repeated lookups (#127)
- **Contextual Tool Narrowing**: `get_tools_for_request_class()` returns only relevant tools per request type (#127)
- **Architectural Drift Detection**: New CI gate (`scripts/ci/check_nodrift.sh`) validates tool schema sync, OTel baseline, and code patterns

### Fixed
- **Rate Limiter Hardening**: Periodic stale-IP cleanup prevents memory growth under sustained load
- **Schema Parser**: Handle multi-line docstring descriptions in tool function signatures
- **Selection Binding**: Harden selection-to-edit binding edge cases (#124)
- **Documentation**: Sync version to v0.10.1, rename gist link to "Gist One-Pager" (#125, #126)

### Changed
- All 23 agent tools now have typed Python function stubs with schema sync tests
- OTel metrics baseline: `cad.request.count`, `cad.request.latency_ms`, `cad.agent.turns`, `cad.tool.success/failure`
- Dependencies: added `shapely>=2.0` for geometry operations
- Test count: 4494 → 4556+ tests

## [0.10.1] - 2026-03-20

### Fixed
- **E2E Production Auth**: Firebase REST API authentication with IndexedDB injection for production test runs
- **E2E Test Stability**: File input selector disambiguation, QnA/design-ops panel detection, session error endpoint interception, replace file test logic

## [0.10.0] - 2026-03-20

### Added
- **Production E2E Test Suite**: 58 new Playwright tests covering every user action against production Firebase + Cloud Run (#124)
  - Auth flow (login, sign-out, re-login, unauthenticated redirect)
  - File uploads (DXF, PDF, DWG, replace, reset, error handling, drag-drop)
  - Document library (upload, load, delete, storage, reconnect, compare)
  - Chat interactions (prompts, chips, keyboard shortcuts, loading indicators)
  - Edit workflow (plan preview, checkboxes, apply, download, validation)
  - Error handling (corrupt files, network errors, session expiry)
- **Entity Selection Hardening**: Click-to-select with `data-testid` attributes, Ctrl+click multi-select, selection persistence (#123)
- **Click-to-Focus Viewer**: Op card click triggers viewer focus highlight with auto-dismiss (#121)
- **PDF-to-DXF Conversion Fidelity**: Tighter geometry conversion with improved path handling (#116)
- **PNG Render in Planning Flow**: Preview image pipeline wired into planning workflow (#115)

### Fixed
- PDF focus test: accept any response type from mock provider
- E2E: use `data-testid` for file input to avoid strict mode violation
- Entity selection state cleanup on session change (#122)

### Changed
- Test count: 4036 → 4494 tests (315 E2E tests in 22 files)
- Model count: 27 → 30 Pydantic schemas
- GitHub Actions: bump checkout v4→v6, setup-node v4→v6, upload-artifact v4→v7, auth v2→v3

## [0.9.0] - 2026-03-09

### Added
- **EPIC-CAD-30: User Accounts, Workspaces & Persistent Work Progress**: Tenant + UserProfile auto-provisioned on first login via Firestore, WorkProgress auto-saves on apply and restores on document load (#113)
- Profile and workspace caches with in-process TTL (5min/10min)
- New endpoints: GET/PUT `/api/profile`, GET `/api/workspace`, save-progress, clear-progress
- Document list now shows `has_work_progress` flag, load/reconnect has `restored` flag

### Fixed
- Add rtree + libspatialindex to Docker image for spatial indexing
- Use semicolons in CAD_ALLOWED_EMAILS to avoid gcloud delimiter conflict

### Changed
- README rewrite for v0.9.0 Drawing Intelligence Platform (#114)
- GCS paths now use `documents/{tenant_id}/{user_id}/{doc_id}/` with legacy fallback

### Documentation
- Comprehensive README update with new positioning as "Drawing Intelligence Platform"

## [0.8.0] - 2026-03-08

### Added
- **EPIC-CAD-13: Objective Intelligence**: Document family abstraction, objective-driven intent layer, zone inference with closed-loop detection and area calculation (#94, #95, #96)
- **EPIC-CAD-14: Professional Precision Controls**: Rotate, copy, scale, mirror transforms with configurable precision (#97)
- **EPIC-CAD-15: Document Persistence**: Upload-once access-always with session durability and persistence UX (#93, #96)
- **Phase 1 Drafting Vocabulary**: R-tree spatial index, entity creation (add_line, add_polyline, add_circle, add_arc, add_text), ENTITY_CAP raised to 5000 (#98)
- **EPIC-CAD-19: Drawing Health Report**: Instant second-opinion diagnostics for drawing quality (#99)
- **EPIC-CAD-20: Intelligent Batch Operations**: Multi-entity operations with spatial awareness (#100)
- **EPIC-CAD-21: Compliance Validation Engine**: Regulation-aware checking with stage handler and endpoint (#102, #108)
- **EPIC-CAD-22: Cross-Drawing Consistency Checker**: Multi-sheet consistency analysis (#107)
- **EPIC-CAD-23: Automated Takeoff Engine**: Count everything — entity quantification pipeline (#103)
- **EPIC-CAD-24: Plain-English Drawing Summary**: Natural language description of drawing contents (#105)
- **EPIC-CAD-25: RFI Generator**: Detect what's missing and generate requests for information (#104)
- **EPIC-CAD-26: Revision Summary Report**: Zone-based area deltas for revision comparison (#106)
- **EPIC-CAD-27: Session Undo/Redo**: Named snapshots with full undo/redo history (#109)
- **EPIC-CAD-29: Agent-Mode API v1**: Stateless API for compliance, takeoff, summary, RFI workflows (#101, #110)
- Beta badge and app audit embed on login page
- 573 new tests: 138 core module tests + 161 mutation-killing tests (Round 2) + 258 mutation-killing tests (Round 3) + 16 hardened/adversarial tests

### Fixed
- Close session auth bypass, memory leaks, and crash vectors (security hardening)
- Eliminate flaky auth tests caused by env var pollution
- Firebase config validation: all 6 vars now required with fail-fast error
- Selected ops deduplication using `set()` to prevent duplicate operations
- Lint and version consistency for release readiness

### Changed
- Test count: 2468 → 4036 tests
- Version bump: 0.7.0 → 0.8.0 (11 new features, major capability expansion)
- Mutation testing kill rate target: 85%

### Documentation
- Phase 6 planning documents for EPIC-CAD-13, 14, 15 (#92)
- v0.7.0 release report
- Mutation testing practices guide (060-TQ-GUID)

## [0.7.0] - 2026-03-07

### Added
- **EPIC-CAD-08: Preview + Apply Workflow**: Structured edit preview with approve/reject, session-scoped audit trail, 3 new endpoints (#86)
- **EPIC-CAD-09: Design Operations Workflow Pack**: Layout recommendations, revision summaries, takeoff candidates, scope summaries (#88)
- **EPIC-CAD-10: Construction Drawing Workflow Pack**: Grid/bay analysis, markup-to-redline reports, batch condition detection, field summaries (#89)
- **EPIC-CAD-11: Session Durability + Scale Readiness**: SessionStore ABC with InMemory + GCS implementations, durable metadata model (#90)
- **EPIC-CAD-12: Evaluation Harness + Quality Governance**: 32-entry capability scorecard, intent classification tests, eval runner script (#91)
- Drawing rotation controls in preview panel
- All 12 epics across 5 phases now COMPLETE

### Fixed
- Session UX improvements and clarification message handling
- Intent router patterns widened for natural language questions
- Cloud Run resources bumped to 8GB/4CPU/600s for large PDF uploads

### Changed
- Test count: 1924 → 2468+ tests
- Golden trajectories: 15 → 27 (all 9 task families)
- Scorecard entries: 0 → 32
- Intent classification accuracy: 96.9%

### Documentation
- After-action reports for EPIC-CAD-08 through EPIC-CAD-12
- Implementation status tracker updated for Phase 5 completion

## [0.6.0] - 2026-03-07

### Added
- **EPIC-CAD-02: Core Contracts + Routing Foundation**: `PlatformResponse` envelope, `TaskFamily` taxonomy, `IntentRouter` with heuristic classification, `CapabilityRegistry` (#74, #75)
- **EPIC-CAD-03: Selection + Markup Interpretation**: `RegionSchema`, `MarkupParser`, `RegionAssociator`, `SelectionDebug` for region-based entity selection (#77)
- **EPIC-CAD-04: Region Q&A Vertical Slice**: Deterministic Q&A pipeline with 8 question types, template-based answers, 6 golden trajectories (#78)
- **EPIC-CAD-05: Repeated-Condition Detection**: 6-signal similarity scoring, spatial clustering, preview/approval workflow (#81)
- **EPIC-CAD-06: Compare + Diff Service Hardening**: Typed compare schema, text-trust scorer, changelog enrichment, export package (#82)
- **SIDEQUEST-CAD-67: Text Positional Accuracy**: `TextGeometry` + `TextProvenance` models, trust hierarchy (NATIVE > BLOCK > VECTOR > OCR), enhanced extraction (#79)
- **Multi-user Workspace**: Google auth integration with email allowlist for team access (#80)
- **IntentCAD Rebrand**: Updated web UI branding and polished login page

### Fixed
- Firestore rules deploy made non-blocking for CI stability
- PDF text display and color detection improvements (#72)

### Changed
- Test count: 1375 → 1924 tests
- Coverage: 95% → 95.24%
- Golden trajectories: 5 → 15 (qna, repeated_condition, edit_plan families)
- Task families tested: 2 → 4

### Documentation
- EPIC-CAD-01: 8 foundation documents (capability audit, target architecture, evaluation plan, roadmap, etc.)
- ARCH-REVIEW-CAD-01: 10-dimension architecture review with CONDITIONAL GO for EPIC-CAD-07 (#84)
- After-action reports for EPIC-CAD-02 and EPIC-CAD-03

## [0.5.0] - 2026-03-06

### Added
- **Interactive WebGL Viewer**: Hardware-accelerated DXF rendering with pan/zoom/rotate in browser (#63)
- **Compare Tab UX Overhaul**: Streamlined revision comparison workflow with improved side-by-side views (#65)
- **DWG on Cloud Run**: Server-side DWG-to-DXF conversion via ODA File Converter for web uploads

### Fixed
- Filter sub-pixel noise entities from PDF extraction to reduce false matches (#68)
- PDF entity colors, classifier heuristics, and render quality guard (#67)
- E2E global auth setup and sidebar close behavior (#66)
- Fetch timeouts, friendly error messages, and request logging in web backend
- Anonymous Firebase users bypass license check (#auth)
- Docker ODA install made optional with file-size guard (#docker)
- E2E test stability: sourced upload batching, suggestion chips, alignment confidence

### Changed
- Test count: 1150 → 1375 tests
- Coverage: 89% → 95% across all modules (#61)
- E2E suite: +36 tests (interactive viewer, sourced uploads)

### Dependencies
- Bump docker/login-action from 3 to 4 (#69)

## [0.4.0] - 2026-03-02

### Added
- **Revision Workflow**: Complete upload → align → review → approve → export pipeline (#60)
  - Alignment ladder with Kabsch rigid transform for geometric alignment (#48)
  - Confidence-scored entity matching with MatchExplanation (#49, #60)
  - Per-op approve/reject with bulk actions in web wizard (#60)
  - Bundle export with alignment_result.json, file hashes, changelog (#50, #60)
- **DWG Support**: Server-side ODA File Converter integration with license gating (#59)
- **Comparison Profiles**: Structural filtering presets (e.g., `structural`, `electrical`) (#55-#57)
  - `ComparisonProfile` schema with layer/entity filters and tolerance settings
  - Titleblock auto-detection to exclude border regions (#58)
  - Profile warnings when >25% entities filtered
- **Revision CLI**: `cad-revision` command for headless revision pipeline
- **Web Enhancements**:
  - Chat UX overhaul with progressive loading, suggestions, history (#39, #41)
  - Separate Apply/Download flow with edited preview (#34)
  - Clear conversation button
  - Playwright E2E tests against deployed app
- Canonical model with stable entity IDs for revision workflow (#47)
- Revision test corpus with clean/nasty taxonomy (#51)
- Manual control-point alignment for large offset drawings (#52)
- Integration tests for alignment ladder orchestrator (#53)
- DiffSummary with headline, per-layer counts, and warnings (#60)
- Xref and dynamic block detection with graceful warnings (#60)
- Semantic DXF validation in E2E + GUI tests (#35)
- Gemini API key provider (`gemini-key`) option

### Fixed
- OpenTelemetry tracing in production Cloud Run (#36, #37)
- Dedicated Cloud Run service account + OTEL env vars in CI deploy (#37)
- Firebase rewrite 401 handling + planner token explosion (#38)
- Silent render failures now surface errors (#38)
- Web layout: drawing preview center, chat sidebar
- Add pymupdf to backend deps for PDF upload support
- Qt event loop flush after QThread.wait() in GUI tests
- CI: GUI module coverage exclusion, web test deps, Qt system package for Noble
- Docker build in GH Actions instead of Cloud Build --source
- UTF-8 encoding for changelog file writes (Windows compatibility)
- Pre-existing lint and test collection failures

### Changed
- Test count: 578 → 1150+ tests (coverage 68%)
- 141 files changed, +19654 lines since v0.3.0

### Dependencies
- Bump google-github-actions/auth from 2 to 3 (#46)
- Bump google-github-actions/deploy-cloudrun from 2 to 3 (#42)
- Bump actions/upload-artifact from 6 to 7 (#45)
- Bump actions/setup-node from 4 to 6 (#43)
- Bump Minionguyjpro/Inno-Setup-Action from 1.2.4 to 1.2.7 (#44)

## [0.3.0] - 2026-02-25

### Added
- Wire OpenTelemetry init in web backend lifespan, enabling all 7 pipeline spans for web requests (#32)
- Google Cloud Trace exporter option (`OTEL_EXPORTER=gcp-trace`) with ADC support on Cloud Run (#33)
- `gcp-trace` optional dependency group in pyproject.toml
- Web OTel tests verifying spans propagate through upload→plan flow

### Changed
- Test count: 573 → 578 tests (coverage maintained at 68%)

### Fixed
- Ruff format compliance across codebase (9 files reformatted)

## [0.2.0] - 2026-02-24

### Added
- **Web MVP**: Firebase Hosting frontend + Cloud Run backend with 65-test suite (#31)
- Paper space / layout editing support (#15)
- Windows packaging & installer infrastructure (#16)
- Live Gemini API test infrastructure with WIF-based CI (#17, #19)
- Responsive pipeline with QThread worker and progress UI (#23)
- Planner hardening: drawing stats, deterministic execution, trace view (#24, #25)
- Vision pipeline integration with PDF-to-edit conversion (#28)
- Validation feedback loop for planner self-correction
- Live PDF-to-edit full journey tests
- v0.2.0 testing infrastructure: ScriptedAgentProvider, golden trajectories, syrupy snapshots (#14)
- Max snapshots cap to EditHistory (default 50) (#26)
- Validator micro-benchmarks in CI (#27)
- Beta testing DevOps operations playbook

### Fixed
- Handle pymupdf 1.27 quad item API change in PDF converter (#29)
- Web backend deps: google-cloud-aiplatform and matplotlib
- Strip mocks from web test suite, fix anonymous auth error handling (#31)
- Use ADC auto-detection for live API tests instead of env var (#18)
- Broaden live test error expectations for GCP API responses (#20)
- Resolve critical audit findings for v0.1.0 (#22)

### Changed
- Test count: 222 → 573 tests (coverage 68%)
- Planner now uses compact summaries by default to reduce token usage

## [0.1.0] - 2026-02-20

### Added
- Initial project scaffolding and repository structure
- DXF reader/writer with ezdxf (model space + paper space layouts)
- Expanded entity type support: LINE, LWPOLYLINE, TEXT, MTEXT, INSERT, CIRCLE, ARC, DIMENSION, HATCH, SPLINE, POLYLINE, ELLIPSE, MLEADER, SOLID, LEADER
- Pydantic schemas for operations, entities, and configuration
- Validator engine with protected layer/block enforcement
- AI revision notes module (deterministic, safe layer insertion)
- Mock LLM planner for offline testing
- Tool-use agent provider with Gemini integration (#12)
- Proxy client for Cloud Run deployment (#12)
- PySide6 desktop UI with undo/redo support (#12)
- DWG/PDF conversion layer with ODA File Converter support (#10)
- PDF to DXF conversion with PyMuPDF and arc-fitting heuristic (#13)
- PNG/PDF rendering for drawing preview (#10)
- Gemini vision pipeline provider on Vertex AI (#11)
- Entity index with spatial and text search (#8)
- Progressive context disclosure for LLM agents (#13)
- Compact drawing summaries to reduce token usage (#13)
- OpenTelemetry instrumentation for pipeline observability (#5)
- GitHub Actions CI/CD (lint, test, security)
- Pre-commit hooks (ruff, formatting checks)
- ADR documents for key architectural decisions
- V1 blueprint and beads planning documents
- Smoke test harness with programmatic DXF fixture
- 222 tests with comprehensive coverage

### Fixed
- Entity parsing for DIMENSION entities without insert points (#13)
- PDF conversion quality with PyMuPDF Bezier curve extraction (#13)
- LLM context overload by using compact summaries instead of full entity dumps (#13)
