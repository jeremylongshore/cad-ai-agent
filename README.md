# cad-dxf-agent v1.0.0

<!-- intent-select-partner:start -->
<p><a href="https://intentsolutions.io/"><img src="https://raw.githubusercontent.com/intent-solutions-io/.github/b82af5d3e7951d85e39ea9e65cc24ee8278722a7/assets/brand/claude-select-partner.svg" alt="Intent Solutions: Claude Partner Network Select Services Partner" width="300" height="95" /></a></p>

Intent Solutions is a Claude Partner Network Select Services Partner.
<!-- intent-select-partner:end -->

Drawing Intelligence Platform for AEC professionals.

Upload a DXF or vector PDF—or a DWG when the optional ODA File Converter is installed—describe what you need in plain English, and get structured edits, compliance reports, quantity takeoffs, health assessments, RFIs, and drawing summaries, all without the AI ever touching your original file.

[![CI](https://github.com/jeremylongshore/cad-ai-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/jeremylongshore/cad-ai-agent/actions/workflows/ci.yml) [![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://github.com/jeremylongshore/cad-ai-agent/blob/main/LICENSE)

**Links:** [Gist One-Pager](https://gist.github.com/jeremylongshore/0303189683f9547c79e1fc1fc68be711) · [Docs](000-docs/000-INDEX.md)

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/U5S225PTME)

For the **Windows desktop**, download and run the installer, launch the editor, and choose **Open File…** to open a DXF. For the **command line**, use the released Python wheel to compare two example drawings. [Windows installer and checksums](https://github.com/jeremylongshore/cad-ai-agent/releases/tag/v1.0.0) · [CLI quickstart](#analyze-your-first-drawing)

This README on `main` also covers features added since v1.0.0. For instructions that match your installed release, use the [v1.0.0 guide](https://github.com/jeremylongshore/cad-ai-agent/blob/v1.0.0/README.md). See the [unreleased changes](CHANGELOG.md#unreleased) for newer workflows.

## Try the browser with an example plan

With Git and Docker Compose installed, start the v1.0.0 browser workstation in a terminal:

```bash
git clone --branch v1.0.0 --depth 1 https://github.com/jeremylongshore/cad-ai-agent.git
cd cad-ai-agent
docker compose up --build
```

Open **http://localhost:3000**. Choose **Open example office plan**, then type **Summarize this drawing** in the chat. The example opens a temporary copy of a 30 × 20 ft office with two outlets. The summary reports six entities and 600 square feet. To work on your own drawing, choose **New File** and upload it.

This single-user setup runs on your computer with a local SQLite document library. First launch needs internet access to build the containers. The walkthrough needs no domain, Firebase account or model API key. For personal access to a workstation on another computer, use an [SSH tunnel](#use-your-workstation-over-ssh). For multiple users, see the [team hosting instructions](#host-the-browser-app-for-a-team).

[Browser setup and storage](#run-the-browser-app-locally) · [Measure a PDF](#measure-a-length-on-a-scaled-pdf-detail) · [Export a takeoff](#export-a-quantity-takeoff)

## What Is This?

**cad-dxf-agent** is a multi-capability platform that handles DXF drawings through natural language. Describe what you need — an edit, a compliance check, a quantity takeoff, a health report — and the platform classifies your intent, selects the right processing pipeline, and delivers structured results.

### Capabilities

| Capability | Description |
|------------|-------------|
| **Edit** | Move, rotate, copy, scale, mirror, delete entities; add lines, polylines, circles, arcs, text, blocks |
| **Compliance** | Built-in ADA, IBC 2021 and residential rule screening with findings and remediation guidance |
| **Health Report** | Drawing quality metrics — layer hygiene, entity stats, potential issues |
| **Quantity Takeoff** | Automated extraction of counts, lengths, areas from drawing entities |
| **Summary** | Plain-English structured narrative of drawing contents |
| **RFI Generation** | Automated Request For Information based on detected ambiguities |
| **Zone Detection** | Closed-loop room/area detection with area calculation |
| **Revision Comparison** | Diff two DXF versions, review changes, apply approved edits |
| **Georeferencing** | Resolve caller, `.prj`, or supported DXF GEODATA CRS metadata and transform drawing points to/from WGS84 |
| **Agent Mode** | Offline tool-use example and a query/edit tool executor for custom agent providers |

### Key Principles

- **Safe edits** — The LLM planner returns structured operations only. It never touches raw DXF data.
- **Two-axis intent classification** — Every prompt is classified by *what* (edit, analyze, compare, query, generate) and *why* (compliance, coordination, documentation, estimation, quality, general).
- **Protected layers** — Configurable layers (TITLE, TITLEBLOCK, SEAL, REVISION) cannot be edited. Enforced at both validator and tool executor levels.
- **Save-as workflow** — Original files are always preserved.
- **Mock mode** — The full pipeline works without an API key for testing and development.

## Scope

| Supported | Not Yet |
|-----------|---------|
| DXF files (2D) | DWG native editing; DWG import/export requires the separately installed ODA File Converter |
| Model space + paper space layouts | |
| LINE, LWPOLYLINE, TEXT, MTEXT, INSERT, CIRCLE, ARC | |
| [Regenerate linked linear, aligned, angular and X/Y ordinate dimensions, plus radii and diameters on circles and arcs](#check-dimensions-before-an-edit) | Nested and cross-layout dimension updates, 3D, fitted and mesh POLYLINE links |
| 13 edit operations (move, edit_text, delete, add_block, rotate, copy, scale, mirror, add_line, add_polyline, add_circle, add_arc, add_text) | |
| [Inspect, measure and compare nested DXF paths](#check-external-dxf-references) · [Save a drawing set](#save-and-reissue-a-drawing-set) · [Issue a host revision with its references](#issue-a-referenced-sheet) | Editing externally owned entities through the host |
| Compliance screening (ADA, IBC 2021, residential), [single-floor exit routes](#trace-a-route-to-a-designated-exit) and [reviewed PDF project limits](#check-a-measured-quantity-against-project-rules) | Regulatory sign-off |
| [Preview title-block rows](#preview-a-title-block-revision), [compare native table cells](#compare-native-table-cells), [check a row returned from CAD](#check-a-native-revision-row-returned-from-cad) and [issue an approved ISSUE_BOX or ruled text grid row](#issue-an-approved-title-block-row), including [frames without placeholders](#fill-an-empty-revision-frame) | Native writes to other templates and ACAD_TABLE entities |
| Health reports + quality metrics | |
| Automated quantity takeoff and [selected DXF spans, routes and area ratios](#measure-dxf-spans-routes-and-area-ratios) | |
| Plain-English drawing summaries | |
| RFI generation | |
| Zone/room detection with area calc | |
| Optional entity elevations and projected/geographic CRS metadata | Full 3D solids and surfaces |
| Offline agent tool loop and custom provider support | |
| Protected layers + AI revision notes | |
| Revision comparison (CLI + web) | |
| Local or self-hosted web app | |
| Desktop app (Windows + Linux) | |
| Pluggable LLM provider (bring your own) | |
| OpenTelemetry tracing (console, OTLP, GCP Trace) | |

### Check dimensions before an edit

In the workstation, open a DXF, propose a move and choose **Review Selected**.
**Dimensions** lists the affected annotations before approval. Expand **Needs review**
to inspect detached dimensions and **Other links** to see the sources of neighboring
annotations. **Save dimension review** exports the original dependency report.
The preview separately shows the proposed measurements in drawing units and the
labels that will print. Check literal labels against the new values before issue.

Try `scale 31 by 1.5 about (0,0)` on `tests/fixtures/revision/dimensions/styled.dxf`.
Both measurements change from 120 to 180 mm. One label prints 180 and the other
keeps the drafter’s literal FIELD. Choose **Approve & Apply** and **Download Edited DXF**.
The coincident locked Survey line and its 120 mm dimension stay unchanged.

In the desktop editor, use **Plan & Preview**, check the operations you want
and choose **Review Selected**. Check the affected handles, printed labels and
detached annotations. Changing the selection requires another review. Choose
**Approve & Apply** and save a new DXF.

After an edit regenerates dimensions, choose **Save dimension receipt** in the
workstation or desktop. Keep the exact DXF from immediately before that edit
and the saved copy. For the example above, save the copy as `edited.dxf` and run

```bash
sheet=tests/fixtures/revision/dimensions/styled.dxf
cad-analyze dimensions "$sheet" --issued edited.dxf --verify dimension-receipt.json
```

The check reads both drawings, finds edits to linked lines, polylines, circles and arcs, rebuilds the
expected measurements and checks native links, labels, graphics and the two file
hashes. It covers the regenerated annotations. Check unrelated geometry and
unresolved warnings separately. A receipt alone cannot establish who authorized
an edit. Desktop Undo and Redo restore the receipt for the active history entry.
Keep the exported JSON to check the copy in another session.

For a pair of revisions, run `cad-revision dry-run original.dxf revised.dxf --dimensions`.
This previews the effects of `apply --approve-all` in memory. Pending decisions
stay pending. Inspect any failures before applying. After saving the delivery,
use `cad-analyze dimensions original.dxf --issued edited.dxf --output receipt.json`
to record a fresh check. Repeat `--edit HANDLE` for each affected source if a
transform left its coordinates unchanged.

For decimal linear and aligned dimensions in the XY plane at zero elevation,
one or both extension points can follow a LINE endpoint or an indexed
LWPOLYLINE or ordinary 2D POLYLINE edge endpoint on the same layout. An unlinked point stays fixed.
Open `tests/fixtures/revision/dimensions/plate.dxf` and request
`scale 31 by 1.25 about (0,0)`. The width grows from 80 to 100 mm while
the clearance to the stationary line shrinks from 40 to 20 mm. Check the
edge numbers in the review. Edge 4 ends at the first vertex on this closed
path. Keep the vertex order intact. A changed vertex count, changed closure,
collapsed linked edge or conflicting snap stops the edit.

For a classic POLYLINE, try the same edit on `classic-plate.dxf` in that
directory. The review identifies the VERTEX handle at the picked end of each
edge. Edge 4 ends at vertex 33. A revision can change the coordinates,
bulges and widths of an ordinary path in place. Match the vertices in order
and keep the same count. The receipt checks both handles of each linked edge.
Use manual review for fitted paths, 3D polylines and meshes.

The edit updates the snap points, native measurement, arrows and label in the
existing dedicated graphics block. An aligned dimension turns with the span.
A linear dimension keeps its projection angle. The app reopens the saved DXF
and withholds the copy if these checks fail. Revision bundles record the results
in `dimension_verification` and can retain independent successful edits.

For a worked angle and circle example, open
`tests/fixtures/revision/dimensions/angles-mm.dxf` and request
`rotate 32 by -30 degrees about (0,0) then scale 33 by 1.5 about (90,0)`.
Both angles change from 90° to 60°. The literal FIELD stays visible. The
circle now reads R30 and Ø60. Undo returns to 90°, R20 and Ø40. To check the
original dependency report, save it before approving and run

```bash
cad-analyze dimensions tests/fixtures/revision/dimensions/angles-mm.dxf \
  --edit 32 --edit 33 --verify dimension-review.json
```

The same zero-elevation and layout limits apply. A two-line angle requires
two LINEs meeting at one endpoint. A three-point angle requires three
verified LINE endpoint picks. The arc stays in the measured sector, with
its original radius. The review displays decimal degrees. A radius or
diameter requires a verified CIRCLE or ARC center snap and matching rim geometry.
Moving or resizing preserves the direction of the dimension line. On a planar
ARC, rotating the arc also turns its arrows. A radius must touch the visible
arc, and a diameter must touch it at both ends. Trimming the sweep requires
review.

Try `tests/fixtures/revision/dimensions/arc-mm.dxf` with
`scale 33 by 1.5 about (90,0) then rotate 33 by 45 degrees about (90,0)`.
Check the counterclockwise arc from 300° through 0° to 255° before approval.
Reopen the copy and check R30 at 45° and Ø60 at 105° and 285°.

For X and Y ordinates, open `tests/fixtures/revision/dimensions/ordinate.dxf`.
Request `move 32 by (15, -5) then move 31 by (5, 2)`. The hole moves to
(65, 40) mm. Its X datum moves to (15, 22), so X changes from 40 to 50 mm.
Y uses a fixed origin at (10, 20), so it changes from 25 to 20 mm.
The third measurement changes from 85 to 80 mm and still prints FIELD.

The origin, feature or both can link to LINE endpoints, indexed LWPOLYLINE
or ordinary 2D POLYLINE edge endpoints or CIRCLE centers on
the same zero-elevation XY layout. Unlinked points stay fixed. The leader
follows the feature and keeps its offset. Readings are absolute distances
along the dimension's local X or Y axis, including on rotated axes.
Check the printed label before issue, especially for manual text.

The app blocks affected changes when a source is deleted, a span collapses,
a sector becomes ambiguous, or a source and its association disagree.
It also guards against shared graphics, locked layers and style drift.
Detached annotations and reviewer mappings require a separate manual check.
No proximity matching is performed.

To see a blocked style mismatch, upload the following file and request `move 31 by (3, -2)`.
Replay the downloaded JSON from the checkout with the installed CLI.

```bash
sheet=tests/fixtures/revision/dimensions/shop.dxf
cad-analyze dimensions "$sheet" --edit 31 --verify dimension-review.json
cad-analyze dimensions "$sheet" --delete 7D --output deletion.json
```

Repeat `--edit` or `--delete` for multiple handles. Verification covers the exact source bytes,
the selected source handles, deletion status and the dependency report. It does not
authorize a transform or check its displacement. The report covers top-level dimensions in
model and paper layouts. A linked linear or aligned dimension has two recorded extension
points matching specific LINE endpoints. A link describes the association only. A manual
label, missing graphics or a locked layer can still require review. Angles driven by polyline
subentities, manually placed text, external references, other snap types and
incomplete associations need manual checks.

For affected linked and mapped pairs the reviewer also renders the original endpoints in
a scratch drawing. **Saved style would change** identifies differences in lines, arcs, arrow
inserts, labels or definition points even before geometry moves. Check those annotations
against the issued drawing. This compares native primitives in order, including arrow
names and scales. It does not compare font files or custom arrow block contents. An
unusual primitive order can require review. The check covers up to 256 affected pairs
and 128 primitives per dimension. Larger cases get an explicit review notice.

To document a detached or disputed association, save a mapping like this as
`mapping.json`. Copy the source digest from the report. Confirm the two endpoints
in definition point order against the original drawing, especially for overlapping lines.

```json
{
  "source_sha256": "84920daf5d59b235bec2d26605390e08476ec10b6a2cac6da39c5ed3a379b428",
  "choices": [{
    "layout": "Model",
    "dimension": "5B",
    "points": [{"handle": "31", "endpoint": "start"}, {"handle": "31", "endpoint": "end"}]
  }]
}
```

Run `cad-analyze dimensions "$sheet" --mapping mapping.json --edit 31 --output mapped.json`.
The CLI checks both picks on the named layout and keeps disputed native links visible.
Use the same mapping when replaying the report. This read-only check leaves the DXF and
its native associations intact.

### Identify drawing sheets and revisions

From a checkout, [prepare the image build](#install-the-patched-image-dependency), then install the CLI with `python -m pip install -r web/backend/requirements-pillow.txt -e '.[convert]'` for PDF support.
Run either example locally. Add `--json` to print the full manifest, or use `--output` to
save a new JSON file for later review.

```bash
cad-analyze manifest tests/fixtures/revision/clean/master.dxf
cad-analyze manifest tests/fixtures/test_pdfs/structural_plan.pdf --revision B --output sheets.json
```

The source SHA-256 identifies the exact input bytes. Within a DXF, use the layout name,
block-record handle and top-level entity handles to locate geometry. Layout bounds are
the approximate XY extents of entities supported by ezdxf. Model units come from
`$INSUNITS`. Paper plot units describe the layout's plot settings. Explicit block
attributes can supply a sheet number, sheet title (`SHEET_TITLE`), or revision. Conflicting values are listed for review.

Within a PDF, use the file hash and one-based page number to locate a sheet. The visual
fingerprint helps match pages after reordering. Pages with the same rendered appearance
are marked for review. Small drawing edits can disappear at thumbnail resolution, and
renderer versions can affect fingerprints. Use the source drawings to confirm matches.
The manifest records the page label separately from the drawing sheet number. It includes
the media and crop boxes, visible bounds, rotation, and PDF UserUnit. The six values in
`to_display` map a source point to the visible page measured from the top left as
`(a*x + c*y + e, b*x + d*y + f)` in page units. Real-world quantities require a calibrated scale.

### Check external DXF references

In **Documents → Check DXF references**, select a ZIP that preserves the project folders. Enter the host path inside the ZIP, such as `plans/site.dxf`, then choose **Check references**. The check leaves the active drawing and library alone until you choose **Save drawing set**. A complete report means all eligible links were resolved. Choose **View and measure paths** to inspect the host and linked paths together. Ordinary single-file commands and the main editor still read the host alone.

Use the installed CLI to inspect the same ZIP or a relocated project directory. The host path is relative to the supplied directory or archive. Save the review in a new file.

```bash
cad-analyze xrefs plans/site.dxf --archive project.zip --output links.json
cad-analyze xrefs plans/site.dxf --root relocated-project --verify links.json
```

To replace an old absolute path, open the affected row, choose **Map recorded path**, enter the target's path in the ZIP and check again. The mapping applies to every occurrence of that recorded path. To declare an intentionally unloaded reference, choose **Mark block unloaded** on the resolved entry. The report flags affected quantities until the block is included again. Repeat the same decisions explicitly when verifying with the CLI.

```bash
cad-analyze xrefs plans/site.dxf --archive project.zip \
  --remap 'C:\Issued\base.dxf' survey/base.dxf \
  --unload plans/site.dxf Underlay --output reviewed-links.json
```

The check follows attachments in each linked model and includes direct overlays. It lists nested overlays as excluded. It stops a circular path at the returning insert, preserves valid siblings and records the exact loop. The report identifies the host layout, parent handles, array cells, original reference paths, source hashes and each resolved placement. Check recorded paths before sharing the JSON.

Exit **0** means complete reference coverage. Exit **1** still gives a report with gaps, even on a successful replay. Do not issue quantities as complete for the listed layouts. Exit **2** means invalid input, a limit violation, a report mismatch or an output error. A missing file never falls back to a matching basename. Absolute paths require explicit remapping. A different unit system requires the corresponding uniform conversion in the native insert scale, which is applied once. Unknown or contradictory units require review.

Use a dedicated project folder with regular DXF files. The check limits each DXF to 25 MiB, the ZIP and total bytes read from drawings to 100 MiB each, the index to 1,024 DXFs in 10,000 entries, and traversal to 100,000 insert cells, 10,000 reference records and 32 levels. Reference reports up to 25 MiB can be replayed. [Try the nested steel drawing set](tests/fixtures/revision/README.md#check-a-relocated-drawing-set)

#### Save and reissue a drawing set

1. In **Documents → Check DXF references**, check a ZIP with **View and measure paths** off. Supply the relative host path for a new project. A ZIP delivered by IntentCAD already identifies its host.
2. Review the included files and resolve every gap. Choose **Save drawing set**. The host, required sidecars and `drawing-set.json` count as one library document. The saved ZIP must fit the 25 MiB per-document limit and the remaining library quota. A temporary source server needs `CAD_LOCAL_LIBRARY_DIR` for persistence. Compose already provides persistent storage.
3. Open the document card to edit the host alone. Approve the edit, then open **Info → Review set**. Choose **Latest saved** or **Original set**. Confirm the host revision and file hashes. **Download verified ZIP** rechecks that preview before delivery. If the saved revision changes, refresh the preview. Unsaved tab changes are excluded.
4. A recipient can use **Check DXF references** on the unopened ZIP. Leave the host blank. Select **View and measure paths** to inspect all placements. Review the original paths and any private content before sharing.

The installed CLI works offline. Start with a clean output directory and keep the original review for independent comparison.

```bash
cad-analyze xrefs plans/site.dxf --root project --output checked.json
cad-analyze xrefs plans/site.dxf --root project --verify checked.json --package issued.zip
cad-analyze xrefs --archive issued.zip --verify checked.json
cad-analyze xrefs --archive issued.zip --geometry
```

The ZIP contains each reachable native DXF once, under its relative name. It omits unrelated files and drawings used solely as suppressed nested overlays. It preserves original DXF bytes, including absolute path strings. IntentCAD reapplies reviewed remaps from the manifest. A separate CAD reader may require manual relinking. The manifest records sizes, hashes, handles and transforms. It detects inconsistencies within the set. To check against the sender's approved revision, verify a separately retained report. Internal consistency alone cannot establish who sent the file.

An incomplete link check can produce a review, but packaging requires complete links. Reopen the ZIP intact or unpack it into a dedicated directory and use `--root`. A changed sidecar, missing file, altered placement or unexpected member can prevent verification. Keep the original for review and prepare revisions from the source project. [Try the editable fixture](tests/fixtures/revision/README.md#reopen-a-portable-set)

#### Review paths and sidecar changes

Choose **Documents → Check DXF references → View and measure paths**. Add a **Revision ZIP** to compare two sets with the same host path and host units. The path mappings and unloaded blocks apply to both sets. Select **Compare paths** and choose a changed path to zoom in. Switch between **Original** and **Revision** at the same scale. The dashed line shows the other version. Inspect the source file, handle, array cells, XYZ endpoints and length. Use **Fit all paths** to see the placement in context. The read-only view never adds foreign handles to the active drawing.

```bash
cad-analyze xrefs plans/site.dxf --archive issued.zip --geometry --output paths.json
cad-analyze xrefs plans/site.dxf --archive issued.zip --compare-archive revised.zip --output changes.json
cad-analyze xrefs plans/site.dxf --root issued --compare-root revised --verify changes.json
```

The report counts each placement once, including coincident placements on separate branches. Plan views project paths onto XY. Lengths use XYZ after the full insertion transform. The length calculation uses native line segments and curves, independent of preview sampling. It covers LINE, straight and bulged polylines, 3D polylines, ARC, CIRCLE, ELLIPSE and supported control-point splines. Totals include paths on hidden and locked layers and use the full geometry before display clipping. Each layout has separate totals by source layer. Paper space uses layout units. Annotations, filled faces, images and viewports are outside the linear measurement and listed separately. This review does not calculate floor area or symbol quantities.

The review matches each owner path, sequence of insert handles and array cells, and entity handle within a host layout. It reports changed file digests separately, even for a metadata change. Renaming a file or replacing handles can appear as removals and additions. An unresolved reference, unmeasurable path or missing model units leaves the affected subtotal incomplete. The report withholds that layout’s change and marks unmatched paths unverified. Exit 1 preserves this warning when replaying a partial report. Geometry review allows 100,000 placed entities and 150,000 preview points per set within the report size limit.

### Drawing review limits

The workstation accepts individual source uploads up to 25 MiB. For local CLI sheet matching, DXF quantity comparisons, redline review and PDF quantity changes, each original can be up to 512 MiB. Use regular files for these operations. Each reviewed label, calibration, saved report or preview can be up to 25 MiB. A sheet comparison accepts up to 1,024 reviewed labels per revision and 4,096 confirmed pairs. Manual redline registration accepts up to 256 point pairs in the workstation. Use the CLI to reopen a larger registration with up to 4,096 pairs.

For the browser PDF ruler, choose a calibration JSON file on your device. The workstation sends the file contents in `calibration_json`. A filename alone is invalid. In the CLI, `--calibration` takes a local file path.

When measuring a PDF, check **all** pages in the calibration against the same original. A missing page or mismatched crop stops the measurement even if the selected page looks correct. A path or area can contain up to 100,000 vertices in total, including up to 1,024 openings.

### Match sheets across drawing revisions

In the workstation, open **Documents → Match sheet sets**, choose a before and after PDF or DXF,
then select **Compare sheets**. Inspect the evidence for automatic matches and the candidate
locators for unresolved sheets. Open either PDF to check the originals. Use **Confirm pair** to
record a decision or **Undo pair** to restore automatic matching. **Download sheet report** saves
both source manifests, SHA-256 hashes, accepted pairs and outstanding sheets. The comparison uses
temporary uploads and works with an empty library. To continue a previous review, select both
originals and the **Saved sheet report**, then choose **Verify and reopen report**. The workstation
checks the source hashes and reproduces the sheet evidence before restoring the reviewer pairs.
Renamed copies of the same drawings work. The report keeps the originally recorded filenames. To start a comparison with reviewed sheet numbers or titles, select the PDF on each side, then choose its **Before reviewed labels** or **After reviewed labels** JSON files. You can select multiple files together. Create them on the original PDF in the workstation or with the CLI as described below. A saved report already contains its reviewed labels. Replacing a drawing clears the labels for that side.

Run `cad-analyze match-sheets before.pdf after.pdf` to see which pages correspond
after a set is reordered. For two native DXFs, a shared drawing fingerprint and
layout block-record handle can identify a renamed layout. You can also compare a printed
PDF with a DXF title block. Supply confirmed PDF labels to match changed pages by
sheet number or title. For example, a reviewed PDF title can match a unique DXF
`SHEET_TITLE` even when the sheet number changes. A repeated shared title requires
review. [DXF header field reference](https://help.autodesk.com/cloudhelp/2026/ENU/AutoCAD-DXF/files/GUID-A85E8E67-27CD-4C59-BE61-4DC9FADBE74A.htm)

```bash
cad-analyze match-sheets tests/fixtures/revision/clean_realworld/master.dxf tests/fixtures/revision/clean_realworld/revision.dxf
cad-analyze match-sheets before.pdf after.pdf --before-label original-number.json --after-label revised-number.json --output matches.json
cad-analyze match-sheets before.pdf revised.dxf --pair page:2 "layout:Roof plan" --json
cad-analyze match-sheets before.pdf after.pdf --resume matches.json --json
```

With `--resume`, the two source arguments must be in their original before/after order.
The saved report supplies its reviewed PDF labels. To change decisions after verification,
pass the complete revised list of `--pair` arguments, or use `--clear-pairs` to restore automatic
matching. Use `--output new-report.json` to save a new copy. Verification checks the evidence
against the drawings. Confirmed text and manual pair choices remain reviewer judgments.

The JSON includes both source hashes and sheet manifests, each accepted pair, the
basis for it, and unresolved sheets on each side. Equivalent printed content can
match across quarter turns and changes to white margins. Thumbnail resolution and
cropping through drawing content can affect that evidence. Repeated or competing
identifiers go to review. Inspect the originals and use a repeatable `--pair` to
confirm a correspondence yourself. Sheet pairing establishes which sheets to compare.
Quantities and geometric alignment require their own evidence.

### Read a printed sheet number or title

Open the drawing in the workstation, choose its **Source PDF** page and select **Review sheet label**.
Pick opposite corners around the printed number or title. Use **Undo point** to adjust the region.
Choose **Sheet number** or **Sheet title**, then type the printed text or select **Suggest text**
to read the region with local English OCR. Check the text against the sheet, select **Confirm label**,
then **Save reviewed label**. The JSON records the PDF hash, page and region and can be used
in **Match sheet sets** or with the CLI. No scale calibration is required.

With the PDF extras installed, run these commands against your own drawing. Replace
the example rectangle with the printed label's corners in displayed page units,
measured from the top left. On a desktop with the `draw` extra installed, omit
`--region` to click two corners. The first command prints an offline OCR suggestion
and its exact region. It requires the Tesseract executable and English language data.

```bash
cad-analyze read-label drawing.pdf --page 1 --field sheet_number --region 20 40 90 70
cad-analyze read-label drawing.pdf --page 1 --field sheet_number --region 20 40 90 70 --confirm-text A101 --output number.json
cad-analyze manifest drawing.pdf --label number.json --json
```

Check the printed label before entering the confirmed text. You can transcribe it
directly with the second command on machines without OCR. Use `--field sheet_title`
for a printed title. Repeat `--label` to include multiple confirmations. The manifest
preserves their page regions, flags conflicting transcriptions and rejects evidence
from a different file revision.

### Check what survived import

Run `cad-analyze inspect-import drawing.pdf --json` to inspect the actual conversion
without keeping a working DXF. Each page shows the source vectors, placed images,
fraction of page area covered by image bounding boxes, and imported geometry count.
The page classification and its confidence are heuristic. The default PDF backend
also reports omitted curve paths and lines or rectangles excluded by its size filter.
The **Source PDF** tab opens the first page, including scanned content. Use the page selector to inspect another sheet. Switch to **Imported geometry** to inspect the editable DXF or **Info** to review import coverage.

Choose **Review markups** to read native PDF comments on the selected page. **Show on sheet** highlights the comment’s rectangle, including on cropped or rotated sheets. Comments outside the visible crop remain in the list. **Save markup list** downloads the comments, page coordinates and original file’s SHA-256. To reproduce that JSON locally, run `cad-analyze pdf-markups drawing.pdf --page 2` with the `convert` extra installed. Flattened redlines are part of the sheet image and have no native comment to list.

#### Apply a PDF comment to a native DXF

On **Source PDF**, choose **Review markups**, then **Show on sheet** beside the comment. Under **Native DXF edit**, choose the original DXF and select **Preview edit**. For duplicate labels, compare their handles, layouts and coordinates, choose the intended one, and preview again. **Save edit preview** downloads the evidence. **Approve and download DXF** rechecks both original files and downloads a new drawing.

The offline reviewer accepts a complete comment such as `rename STORE to ARCHIVE`, `move 31 by (8, -3)`, or `add line from (5, 5) to (25, 15) on layer "Plan"`. Moves use native XY offsets in the target layout. Line placement uses model-space coordinates on an existing layer. The PDF rectangle identifies the source comment. Coordinates for the new geometry come from the comment itself. Protected targets, ambiguous labels and instructions without sufficient placement information stay in review.

To try the included [marked sheet](tests/fixtures/revision/redline/comments.pdf) and [native drawing](tests/fixtures/revision/redline/issued.dxf) from the repository root, run:

```bash
seed=tests/fixtures/revision/redline
cad-analyze review-redline "$seed/comments.pdf" "$seed/issued.dxf" --page 2 --slot 1 --save-preview store-preview.json
cad-analyze review-redline "$seed/comments.pdf" "$seed/issued.dxf" --approve store-preview.json --output reviewed.dxf
```

The first command proposes renaming handle `32` from STORE to ARCHIVE. The second writes the new DXF and prints a receipt with its SHA-256 and affected handle. To resolve the duplicate TAG on the Detail layout, use `--page 2 --slot 2 --handle 39` when previewing. Exit status 0 means ready or applied, 1 means the markup needs review, and 2 indicates an input or replay error. Existing output files are preserved.

### Locate a PDF comment in model coordinates

With the comment selected and its native DXF open under **Native DXF edit**, choose **Locate comment in model**. Expand **Registration controls** to inspect each shared label, its native handle, and both sets of coordinates. **Save comment location** downloads the source hashes, the displayed PDF rectangle and its four native model corners. Location is read-only.

The fit uses exact, unique plotted text labels and baseline-left native model-space `TEXT` in the XY plane. At least four distinct labels must span the view. Dropping any one label must predict its position within one displayed PDF page unit. The whole comment must lie inside the control polygon. Duplicate labels are listed and excluded. A scan, a drawing with too few labels, or views with conflicting scales can return **needs_review**. Check the registration against the intended viewport on multi-view sheets.

To reproduce the included cropped, rotated sheet:

```bash
seed=tests/fixtures/revision/registration
cad-analyze locate-redline "$seed/grid.pdf" "$seed/grid.dxf" --page 1 --slot 1 --save-report grid-location.json
```

The first corner is X 430, Y 1480 millimetres. Slot 2 straddles the grid boundary and returns review status (exit 1).

**Register a scan or an unlabeled viewport.** Select a native PDF comment and the original DXF, then choose **Pair sheet and model points manually**. Pick a recognizable landmark in each view, or enter its displayed sheet X/Y and native model X/Y. Choose **Add point pair**. Use at least four distinct landmarks that surround the comment. Increase **Sheet zoom** to place a point more precisely. **Locate comment in model** reports how accurately the remaining pairs predict each point. Remove and replace a mispaired landmark before previewing an edit.

The workstation reuses the paired points for other comments on that source page and DXF. Changing the native source clears them. Saved manual previews record the reviewer coordinates and both source hashes. The CLI rechecks the same fit, target membership and layer rules on approval. A consistent set of picks can still identify the wrong viewport, so inspect the matched geometry.

To continue on another day or workstation, choose **Save comment location**. Open the original PDF, select any comment on the same page, supply the original DXF, then choose the JSON under **Reopen saved manual location**. Renamed copies work if the file contents match. Reopening restores the point pairs and recalculates the fit and targets for the current comment. Select the intended handle before previewing an edit.

To reproduce the scanned piping example from the command line:

```bash
seed=tests/fixtures/revision/footprint
points=(--control 30,40:440,1300 --control 30,200:760,1780 --control 130,200:460,1980 --control 130,40:140,1500)
cad-analyze locate-redline "$seed/piping-scan.pdf" "$seed/piping.dxf" --page 1 --slot 1 "${points[@]}" --save-report registration.json
cad-analyze locate-redline "$seed/piping-scan.pdf" "$seed/piping.dxf" --page 1 --slot 2 --registration registration.json
cad-analyze review-redline "$seed/piping-scan.pdf" "$seed/piping.dxf" --page 1 --slot 1 --registered-handle 3E --registration registration.json --save-preview scan-move.json
cad-analyze review-redline "$seed/piping-scan.pdf" "$seed/piping.dxf" --approve scan-move.json --output piping-from-scan.dxf
```

**Select geometry under the comment.** After locating a comment, inspect its native targets. The workstation lists visible model-space lines, circles, arcs, ellipses and ordinary polyline strokes that intersect the mapped rectangle in XY. Text and block references are listed by their insertion point. An enclosing circle or closed outline appears only if its stroke reaches the rectangle. Check the layer and handle when projections overlap.

Choose **Select … from comment**, then **Preview edit**. The saved preview includes the registration and selected handle. **Approve and download DXF** rechecks both source files, the selection and the layer rules, then writes the edited copy. To try the same move in the CLI:

```bash
seed=tests/fixtures/revision/footprint
cad-analyze locate-redline "$seed/piping.pdf" "$seed/piping.dxf" --page 1 --slot 1
cad-analyze review-redline "$seed/piping.pdf" "$seed/piping.dxf" --page 1 --slot 1 --registered-handle 3E --save-preview pipe-move.json
cad-analyze review-redline "$seed/piping.pdf" "$seed/piping.dxf" --approve pipe-move.json --output piping-reviewed.dxf
```

Handle `3E` moves by X 8 and Y −3 mm. The crossing survey line on locked handle `3F` stays at its issued coordinates.

A new working DXF carries its PDF import status when geometry is missing or coverage
could not be assessed. Automatic whole-drawing takeoff then asks for source review.
An estimator can still measure a known detail using a confirmed viewport on the
original PDF. Regenerate older working files to obtain import evidence.

For DWG, `cad-analyze inspect-import drawing.dwg --json` reports ODA availability and
conversion success separately. Verify geometry against the original before relying on
the result.

### Measure a length on a scaled PDF detail

Choose a clearly labeled dimension and a rectangle containing only geometry drawn at that
scale. For example, if the printed reference reads **12 feet**, run these commands on a
desktop with a display. The first command opens the page twice. Click opposite corners
of the detail, then the two ends of the 12-foot dimension. The second command opens the
same page with the confirmed viewport outlined. Click the endpoints of the length you need.

```bash
python -m pip install -r web/backend/requirements-pillow.txt -e '.[convert,draw,gui]'
cad-analyze calibrate-pdf drawing.pdf --page 1 --distance 12 --unit ft --output plan.json
cad-analyze measure-pdf drawing.pdf --page 1 --calibration plan.json --unit mm --json
```

Enter a printed dimension with its unit symbol in **Known distance**, for example `2 400 mm`. With **m** selected, this saves as **2.4 m**. The CLI accepts the same label with `--distance "2 400 mm" --unit m`. Use `mm`, `cm`, `m`, `in`, `ft`, or `yd`. A period marks decimals and spaces can group thousands.

Enter a printed architectural dimension directly in **Known distance** or pass it to
the CLI as a quoted argument, for example `--distance '12′-6 1/2″' --unit in`.
That reference saves as **150.5 in**. Straight foot and inch marks, typographic
primes, and fractions such as `6½″` are accepted. A bare number or fraction uses the selected
reference unit, so `6 1/2` with **ft** selected means 6.5 ft. The measurement output unit can be chosen independently.

For another detail or page, add `--extend plan.json` to the calibration command and write
a new file with `--output`. Pass that combined file when measuring. A result includes the
source hash, page, selected endpoints, reference dimension, and unit. Segments outside a
confirmed viewport or crossing a conflicting inset require review. Calibrate again for a
revised file. A single reference assumes uniform scale within the selected rectangle.

For a headless workflow, [install PDF support](#install-the-patched-image-dependency) and pass `--viewport X1 Y1 X2 Y2` and
`--reference X1 Y1 X2 Y2` when calibrating, then `--line X1 Y1 X2 Y2` when measuring.
Coordinates are displayed PDF page units, measured right and down from the top left of
the rotated, cropped page. Newly converted PDF-to-DXF files store unitless paper geometry.
The default PDF importer preserves the drawn endpoints of straight walls, including
diagonals on rotated pages. Regenerate older PDF conversions before relying on their
wall junctions or DXF units header.

### Measure a routed length on a PDF

Use `measure-path-pdf` for pipe, conduit or cable runs drawn as connected straight segments. Calibrate the detail first, then click the start, each bend and the end in order. Right-click to undo a point, press Enter to finish, or Esc to cancel. The preview connects the selected points. A return to the starting point counts only if you select it again.

For a point-and-click trace, run `cad-analyze measure-path-pdf drawing.pdf --calibration plan.json --unit ft`. To try it headlessly with the included slab plan, trace its 40 ft top edge and 30 ft right edge in a new directory.

```bash
cad-analyze example --pdf-sheet route-sheet.pdf
cad-analyze calibrate-pdf route-sheet.pdf --unit ft --distance 40 --output route-scale.json \
  --viewport 50 80 520 440 --reference 100 94 500 94
cad-analyze measure-path-pdf route-sheet.pdf --calibration route-scale.json --unit ft \
  --vertex 100 120 --vertex 500 120 --vertex 500 420 --output route.json
```

The saved `route.json` has segment lengths `[40, 30]` and a total of `70 ft`. The JSON records the vertices in order, each segment length in the requested unit, the total, the page and source hash, and the calibration evidence. A confirmed viewport must cover the whole run. A leg touching a conflicting scale sends the measurement back for review.

### Measure an area on a scaled PDF detail

After calibrating the detail, trace the perimeter of a room or slab. Click each corner
in order, including the corners of any recess. Press Enter to finish, right-click to
undo the last point, or press Esc to cancel.

```bash
cad-analyze measure-area-pdf drawing.pdf --page 1 --calibration plan.json --unit ft --json
```

For a headless trace, supply each corner with a repeated `--vertex X Y` argument.
The command closes the outline for you. For example, if 60 displayed page units
represent 2 feet, this L-shaped outline measures 5 square feet:

```bash
cad-analyze measure-area-pdf drawing.pdf --calibration plan.json --unit ft \
  --vertex 10 10 --vertex 100 10 --vertex 100 40 \
  --vertex 70 40 --vertex 70 70 --vertex 10 70
```

#### Try the included slab plan

The CLI includes a [dimensioned slab plan](src/cad_dxf_agent/examples/slab/slab.pdf)
with a stairwell and a service shaft. From a directory where you can save files,
export the sheet and calibrate it against the printed 40 ft dimension:

```bash
cad-analyze example --pdf-sheet slab.pdf
cad-analyze calibrate-pdf slab.pdf --unit ft --distance 40 --output slab-scale.json \
  --viewport 50 80 520 440 --reference 100 94 500 94
```

On a desktop, run the following command. Click the four outside corners and press
Enter, then do the same for the stairwell and the shaft. Each window shows the
earlier outlines. Include one `--opening` per deduction.

```bash
cad-analyze measure-area-pdf slab.pdf --calibration slab-scale.json --unit ft --opening --opening
```

For an exact headless check, use the page coordinates below. The slab is 40 × 30 ft,
the stairwell is 6 × 10 ft and the shaft is 4 × 5 ft. The result should be
`1120 ft2 net (1200 ft2 gross, 80 ft2 deducted)`.

```bash
cad-analyze measure-area-pdf slab.pdf --calibration slab-scale.json --unit ft \
  --vertex 100 120 --vertex 500 120 --vertex 500 420 --vertex 100 420 \
  --opening 170 180 230 180 230 280 170 280 \
  --opening 385 295 425 295 425 345 385 345 --output slab-net.json
```

The saved report records the gross area (`gross_area`), each opening's
vertices and area (`openings`), total deductions (`deducted_area`) and net area
(`physical_area`). All areas use the reported square unit, such as `ft2` or `m2`.
The record includes the source hash, page, exterior vertices and calibration references.
Trace each opening strictly inside the exterior, with space between openings. Include
edge recesses in the exterior trace. The entire gross footprint, including openings,
must lie within a confirmed viewport and use one scale.

### Verify a PDF quantity against its original files

For a length, route or area, export a separate evidence file after measuring.
The slab example above records 1,120 ft² net. A reviewer can recalculate that
quantity and check the page, crop, rotation, scale and units in one command.

```bash
cad-analyze review-pdf-measurement slab-net.json --source slab.pdf \
  --calibration slab-scale.json --export-evidence slab-evidence.json
cad-analyze review-pdf-measurement slab-net.json --source slab.pdf \
  --calibration slab-scale.json --check-evidence slab-evidence.json
```

Choose a new filename for the export. Give the reviewer all four files.
Version 1 records SHA-256 hashes of the original PDF, full calibration and saved
measurement. Even reformatting either input JSON file changes its hash. A mismatch
returns exit code 2. This check establishes consistency with the supplied files.
It cannot authenticate their author or confirm the accuracy of the chosen scale.

### Check a measured quantity against project rules

A reviewer can compare a verified PDF length, routed length or net area with a
project limit. Try the [example rules](tests/fixtures/pdf_review/project-rules.json)
from the repository root. They use a fictional specification and assign the
exact [issued trace](tests/fixtures/pdf_review/issued-area.json) to the ground
floor. The slab has 40 × 30 − 6 × 10 − 4 × 5 = **1,120 ft²** remaining.
It meets the example minimum exactly.

```bash
cad-analyze review-pdf-measurement tests/fixtures/pdf_review/issued-area.json \
  --source src/cad_dxf_agent/examples/slab/slab.pdf \
  --calibration tests/fixtures/pdf_review/issued-calibration.json \
  --rules tests/fixtures/pdf_review/project-rules.json --export-evidence findings.json
```

Repeat with `--check-evidence findings.json` in place of `--export-evidence findings.json`.
The CLI recalculates the measurement and every finding from the supplied files.
Exit code 0 means the calculation or replay succeeded. Read each finding for
the outcome. Invalid files, changed findings and a changed rules file during
replay return 2. Keep the original rule file with each review.

To check your own trace, copy the example rules. Set `measurement_sha256` to
the SHA-256 of your saved measurement JSON and confirm its `level`. Use one
entry per rule ID. Record the specification, section, version, reviewer,
applicable levels and absolute tolerance. Set the operation to `pdf.length`,
`pdf.path_length` or `pdf.net_area` and use the measurement’s exact unit.
Set `review_status` to `reviewed` only after review. The CLI cannot authenticate
a reviewer or infer the level from the sheet.

- `pass` and `fail` compare the measured value to the minimum minus tolerance
  or the maximum plus tolerance. Equality passes.
- `not_applicable` means the identified level falls outside the rule’s scope.
- `needs_review` flags missing review details, a different trace, incompatible
  units, incomplete coverage or a regulatory provision. Rules with
  `basis` set to `regulatory` can record a jurisdiction and section but always
  require qualified review. This workflow provides no regulatory sign-off.

### Review a saved PDF measurement

For a straight length, route or area, add `--output report.json` when measuring to save
the evidence directly and print the quantity. Choose a new filename for each report.
Add `--json` to also print the full record. Send the saved JSON, the original PDF
and the full calibration JSON together.
To verify the 70 ft route from the example above, run the following command.

```bash
cad-analyze review-pdf-measurement route.json --source route-sheet.pdf --calibration route-scale.json --pdf route-review.pdf
```

The first page shows the trace and its scale reference on the drawing. The second
zooms in on the trace. Area reviews also mark each deducted opening. Use the marked
copy to check the selected geometry and reference against the printed drawing.
Verification checks the source revision, replays the trace and compares the quantities
and intersecting calibrations with the saved report. It also accepts older exterior-only
area reports. Omit `--pdf` to verify with the `convert` extra alone. Exporting a marked
copy requires the `draw` extra and a new output filename. Both modes work headlessly.

### Measure a PDF detail in the self-hosted browser

Upload the original PDF to the workstation and open **Source PDF**. Select the plan page, then choose **Calibrate viewport**. Click two opposite corners enclosing a detail at one scale. Click the endpoints of a printed dimension within that viewport, enter its known physical distance and unit, and choose **Confirm scale**. You can also enter each point using Page X and Page Y in the displayed crop, measured right and down from the upper left.

Choose **Measure length**, pick the endpoints, select the output unit and choose **Calculate length**. Both points and the segment between them must lie in a confirmed viewport. A conflicting scale along the segment requires the viewport definitions to be reviewed. Use **Save calibration** and **Save measurement** to keep the JSON outside the browser session. **Open calibration** restores scales for the same original PDF. To verify a downloaded length in the CLI:

```bash
cad-analyze review-pdf-measurement downloaded-length.json --source original.pdf --calibration downloaded-calibration.json
```

For a worked check, export the bundled slab with `cad-analyze example --pdf-addendum addendum.pdf`, upload it, and select page 2. The viewport from (80, 80) to (320, 300) contains the 40 ft reference from (100, 94) to (300, 94). Measuring from (100, 120) to (100, 280) gives **32 ft**.

For a pipe, conduit or cable run, choose **Measure route**. Pick the start, each bend and the endpoint in order, then choose **Calculate route**. Expand the leg count to review each length. Use **Edit route** and **Pick action** to insert a missed bend or change an existing point. **Undo route edit** restores a removed or changed point. The route stays open unless you explicitly pick the start again.

On the issued slab, trace the 40 ft top edge and the 30 ft right edge. The route measures **70 ft**. Save the measurement and calibration, then run `cad-analyze review-pdf-measurement downloaded-path.json --source slab.pdf --calibration downloaded-calibration.json` to replay both legs against the original sheet.

For a floor or slab, choose **Measure area** and trace its outside corners in order. The last corner connects to the first automatically. Choose **Add opening** for each stairwell, shaft or other deduction and trace its corners. Use **Outline** to revisit a boundary and **Undo point** to correct its last pick. **Calculate area** shows gross area, each opening, total deductions and net area. **Edit outlines** lets you revise a completed trace.

On the [included issued slab](src/cad_dxf_agent/examples/slab/slab.pdf), the 40 × 30 ft perimeter gives 1,200 ft² gross. The 6 × 10 ft stairwell and 4 × 5 ft shaft deduct 80 ft², leaving **1,120 ft² net**. The worked CLI example above gives the exact coordinates. Use **Save measurement** and **Save calibration** to download both files, then verify the area from the original sheet:

```bash
cad-analyze review-pdf-measurement downloaded-area.json --source slab.pdf --calibration downloaded-calibration.json
```

### Reopen a saved PDF measurement in the browser

Open the original drawing in the workstation. In **Source PDF**, choose **Open calibration** and select the full calibration JSON, then **Open measurement** and select a saved length, route or area JSON. The workstation checks the drawing revision, page, scale, picked geometry and recorded quantities. A successful review opens the recorded sheet and marks the trace on the original. A changed value or incompatible source produces an error.

Choose **Save marked PDF** to download a full-sheet view and a magnified detail with the quantity, original filename, page number and SHA-256. The same export is available immediately after calculating a takeoff. Use **Save measurement** and **Save calibration** to pass both JSON records to the next reviewer alongside the original drawing. Editing a verified route or area starts a new calculation.

To try it, use the [slab addendum](src/cad_dxf_agent/examples/slab/addendum.pdf), [calibration](tests/fixtures/pdf_review/calibration.json) and [saved depth](tests/fixtures/pdf_review/length.json) from this checkout. The plan opens on page 1. Selecting the saved depth takes you to the 32 ft measurement on page 2.

### Compare a PDF quantity across revisions

In the self-hosted workstation, choose **Compare PDF quantities** in the document library. With a drawing open, choose **Info** to reveal the library. Select the before and after PDFs, their full calibrations, and a saved measurement for each. Name the scope you measured on both sheets, choose an output unit and decimal places, then choose **Calculate change**.

The result verifies each trace, converts both quantities to the selected unit and shows their signed difference. Open a source link to inspect the recorded PDF page, or expand **Recorded measurement** to see the original legs or area deductions. **Save change JSON** exports replayable evidence. **Save change CSV** exports the rounded quantities, filenames, page numbers and source hashes. You can start directly from **Compare PDF quantities** in Documents on the opening screen. On a phone, scroll below the drawing upload and example button to find Documents. To verify a received ZIP, choose **Open a review ZIP**, select the file, and click **Verify review ZIP**. The workstation replays both measurements and checks the delivered spreadsheet byte for byte. Click either source filename to inspect its recorded page, or save the verified CSV. For an extracted handoff, choose **Reopen a saved change** and supply the JSON, original PDFs, and calibrations.

For the included slab, use [the issued PDF](src/cad_dxf_agent/examples/slab/slab.pdf), [issued scale](tests/fixtures/pdf_review/issued-calibration.json) and [issued area](tests/fixtures/pdf_review/issued-area.json) before the revision. Use [the addendum](src/cad_dxf_agent/examples/slab/addendum.pdf), [revised scale](tests/fixtures/pdf_review/calibration.json) and [revised area](tests/fixtures/pdf_review/area.json) after it. In feet, the net areas are 1,120.00 and 1,180.00 ft², giving **+60.00 ft²**.

Select the same scope on the issued and revised plans and save one measurement for each. Compare two linear quantities (straight or routed) or two net areas. The command checks both original PDFs, the selected pages and the full calibration files. The reviewer chooses the corresponding scope on each drawing.

To try the installed example, first save `slab.pdf`, `slab-scale.json` and `slab-net.json` using the [issued slab walkthrough](#try-the-included-slab-plan). The addendum moves the plan to page 2, changes the plot scale, increases the slab depth to 32 ft and widens the stair opening to 8 ft. Use its printed metric reference and save the revised net area in square metres.

```bash
cad-analyze example --pdf-addendum addendum.pdf
cad-analyze calibrate-pdf addendum.pdf --page 2 --unit mm --distance 12192 \
  --viewport 80 80 320 300 --reference 100 94 300 94 --output addendum-scale.json
cad-analyze measure-area-pdf addendum.pdf --page 2 --calibration addendum-scale.json --unit m \
  --vertex 100 120 --vertex 300 120 --vertex 300 280 --vertex 100 280 \
  --opening 125 140 165 140 165 190 125 190 \
  --opening 240 220 260 220 260 245 240 245 --output addendum-net.json
cad-analyze compare-pdf-measurements slab-net.json addendum-net.json --scope "Level 01 slab" --unit ft \
  --before-source slab.pdf --before-calibration slab-scale.json \
  --after-source addendum.pdf --after-calibration addendum-scale.json --output slab-change.json
```

The issued slab has 1,120 ft² net. The revised plan has 1,280 ft² gross and 100 ft² of openings, giving 1,180 ft² net and a **+60 ft²** change. The comparison rounds each verified quantity to the selected decimal places before subtracting issued from revised. Use `--decimals 0` through `6` to change the default of two. The JSON retains both original traces, their source hashes, pages, calibration references and unrounded measurements.

Choose **Download review packet** in the verified browser result, or pass `--output change.zip` to either CLI command. The ZIP contains both original PDFs, both full calibrations, the comparison JSON and CSV, and a marked sheet and enlarged trace detail for each revision. Each marked PDF shows the original measurement units. The spreadsheet uses the common comparison unit. Packet export requires the CLI’s `draw` and `convert` extras when installed separately.

With the same software, rendering settings, input files and review data, repeated PDF and DXF quantity packet exports have the same SHA-256. Use the ZIP checksum to check a repeat delivery. To verify what was measured, replay the evidence inside.

Pass the received ZIP to a PDF-enabled CLI to verify both original sheets, their calibrations and the delivered spreadsheet in one command. The CLI replays each trace at its recorded page and scale and compares the reproduced CSV byte for byte with `change.csv` before writing output.

```bash
cad-analyze review-pdf-change pdf-change.zip --output verified-change.csv
```

To inspect the marks, open `before/marked.pdf` and `after/marked.pdf` in the archive. For a loose JSON handoff, supply both drawings and calibrations as below. These same files also work with **Reopen a saved change** in the workstation.

```bash
cad-analyze review-pdf-change slab-change.json \
  --before-source slab.pdf --before-calibration slab-scale.json \
  --after-source addendum.pdf --after-calibration addendum-scale.json --output slab-change.csv
```

A missing trace, mismatched PDF, incompatible quantity or conflicting scale stops the comparison before it writes an output file. Use a fresh filename for each export.

### Geospatial coordinates

`load_dxf()` resolves coordinate references in fail-closed precedence order: an explicit caller
override, a same-name `.prj` sidecar, then supported DXF GEODATA. A present but invalid CRS, or a
known `$INSUNITS` value that contradicts a projected CRS, raises `CRSResolutionError` instead of
silently producing incorrect coordinates.

```python
from cad_dxf_agent.core.crs import drawing_to_wgs84
from cad_dxf_agent.core.dxf_reader import load_dxf
from cad_dxf_agent.models.cad_schema import Point2D

context = load_dxf("site.dxf", crs="EPSG:26916")
longitude_latitude = drawing_to_wgs84(Point2D(x=500000, y=3600000), context.crs)
```

For full details see:
- [v1.0.0 workstation overview and operator guide](https://gist.github.com/jeremylongshore/0303189683f9547c79e1fc1fc68be711#file-0-cad-dxf-agent-one-pager-and-operator-audit-md). The second file in the Gist archives the v0.11.0 Firebase deployment.
- [000-docs/ index](000-docs/000-INDEX.md) — complete documentation inventory (60+ docs)
- [V1 Blueprint](000-docs/007-AT-ARCH-v1-blueprint.md) — engineering architecture and module map
- [ADR: LLM Plans, Not DXF Edits](000-docs/005-AT-ADEC-llm-plans-not-dxf.md) — core architectural decision

## Quickstart

### Analyze your first drawing

With Python 3.11 or 3.12, download the [v1.0.0 wheel](https://github.com/jeremylongshore/cad-ai-agent/releases/download/v1.0.0/cad_dxf_agent-1.0.0-py3-none-any.whl) into an empty directory and open a terminal there. The first install downloads Python dependencies. The installed CLI analyzes DXF files offline without a domain, account, or model API key.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install ./cad_dxf_agent-1.0.0-py3-none-any.whl
cad-analyze example --output office.zip
```

The installed CLI compares two bundled office plans. Look for **PARTITIONS +20.00 ft** and **OUTLET +1.00 ea**. Extract `office.zip` to open the DXFs in a CAD viewer or follow its README to review the quantity schedule. You can run `cad-analyze example` from any directory. To use features listed under Unreleased, clone the repository’s `main` branch and run `python -m pip install .` from its root in a virtual environment.

On Windows PowerShell, create the environment with `py -m venv .venv` and activate it with `.\.venv\Scripts\Activate.ps1`. Run `cad-analyze health your-drawing.dxf --json` to analyze your own drawing. Use `cad-analyze summary` for a description, `cad-analyze takeoff` for quantities, or `cad-revision diff` to compare two DXFs.

To ask Claude Code about a drawing, keep the virtual environment active and run `claude --plugin-dir ./plugin` from the repository root. For example, ask it to run a health report on the sample DXF. The plugin invokes the local analysis commands. [Plugin guide](plugin/README.md)

#### Install the patched image dependency

The base DXF CLI does not require Pillow. PDF conversion, drawing previews and the
developer environment do. The [Pillow advisory](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)
affects releases through 13.0.0. Until a patched release is available, install image
extras from this checkout or its source archive with the supplied requirements file.
It pins the [upstream fix](https://github.com/python-pillow/Pillow/commit/f1d7ae17507a9131ee5f7599dd045a6ef4d40e08)
and the SHA-256 of its source archive. The resulting build is a development snapshot.
Asking PyPI alone for these extras can fail while it has no matching release.

The verifier checks the source digest, then compares the loaded Python and native
image modules with the paths and SHA-256 hashes in Pillow’s installation record.
Both API images run this check as the app user after removing the build tools.
If the imported version or location differs, run
`python -c "import PIL, sys; print(sys.executable, PIL.__version__, PIL.__file__)"`.
Activate the intended environment and remove stale entries from `PYTHONPATH`
before retrying. For changed or missing files, reinstall Pillow as shown below.

For Ubuntu, install the compiler and headers in your development environment.
The Docker builds handle these steps for you.

```bash
sudo apt-get install build-essential python3-dev libjpeg-dev zlib1g-dev libfreetype6-dev
python -m pip install -r web/backend/requirements-pillow.txt ".[draw,convert]"
python scripts/verify_pillow.py
```

On Windows x64, use the Visual Studio C++ build tools and vcpkg. In PowerShell,
with `VCPKG_ROOT` set to the vcpkg installation directory, prepare the libraries
before running the two Python commands above.

```powershell
./scripts/prepare_pillow.ps1
```

**Using uv on Linux.** After installing the native headers above, create an
environment with pip included. Run these commands from the repository root.

```bash
uv venv --seed --python 3.12 .venv
source .venv/bin/activate
python -m pip install -r web/backend/requirements-pillow.txt ".[draw,convert]"
python scripts/verify_pillow.py
```

Keep pip for the source install. In our tests, `uv pip install` checked the
download but left the installed archive digest empty. The verifier requires
that digest even if the version matches. If verification reports a missing
digest, activate the affected environment. If it lacks pip, run
`uv pip install pip` first. Then rebuild only Pillow and verify again.

```bash
python -m pip install --force-reinstall --no-deps -r web/backend/requirements-pillow.txt
python scripts/verify_pillow.py
```

Rebuild existing workstations or reinstall the affected extras in a fresh environment.
The verification script checks the downloaded source identity and exercises PNG,
JPEG and ImageMath. It expects a direct source installation. Keep the requirements
file and build record with any offline wheels you prepare.

#### Install the CLI on a disconnected workstation

On a connected computer, use the same operating system, CPU architecture and Python version as the destination. On Linux, use the same distribution and release so the native wheels are compatible. Start in an empty directory with the v1.0.0 wheel from the quickstart. Run `python -m pip hash cad_dxf_agent-1.0.0-py3-none-any.whl` and compare its SHA-256 with the wheel entry in the published [release checksums](https://github.com/jeremylongshore/cad-ai-agent/releases/download/v1.0.0/SHA256SUMS).

```shell
python -m pip download --only-binary=:all: --dest wheelhouse ./cad_dxf_agent-1.0.0-py3-none-any.whl
python -m zipfile -c cad-cli-offline.zip wheelhouse
python -m pip hash cad-cli-offline.zip
```

Transfer `cad-cli-offline.zip` to an empty directory on the workstation. Run `python -m pip hash cad-cli-offline.zip` there and check it against the digest you recorded on the connected computer. Once they match, extract the archive and install into a fresh environment. The commands below use a POSIX shell. In PowerShell use `.\.venv\Scripts\Activate.ps1` for the activation line.

```shell
python -m zipfile -e cad-cli-offline.zip .
python -m venv .venv
. .venv/bin/activate
python -m pip install --no-index --no-cache-dir --find-links=wheelhouse ./wheelhouse/cad_dxf_agent-1.0.0-py3-none-any.whl
python -m pip check
cad-analyze example --output office.zip
```

The example should report **PARTITIONS +20.00 ft** and **OUTLET +1.00 ea**. This archive installs the base DXF CLI. If pip reports that it cannot find a matching distribution, check the named dependency and rebuild the wheelhouse on a matching connected computer with a compatible binary wheel available.

### Inspect selected drawings from an MCP client

Use a local Model Context Protocol (MCP) client to review a drawing pair without
giving it a shell or directory access through this server. The host starts
`cad-mcp` over standard input and output. There is no network listener, account
or model key to configure. The client can forward returned drawing data to its
own model provider. Choose a client and files approved for that use.

From a checkout with the virtual environment active, run
`python -m pip install '.[mcp]'`. For PDF operations, follow the
[image installation instructions](#install-the-patched-image-dependency)
and use `python -m pip install -r web/backend/requirements-pillow.txt '.[mcp,convert]'`.

The local server uses Python MCP SDK 2.4.1. The `capabilities` tool reports the
protocol used by the current request. The server supports the 2025-11-25
handshake and 2026-07-28 requests.

Configure your client's stdio server with absolute paths. Replace both sample
paths below. On Windows the executable is `.venv\\Scripts\\cad-mcp.exe`.

```json
{
  "mcpServers": {
    "cad": {
      "command": "/path/to/checkout/.venv/bin/cad-mcp",
      "args": [
        "--workspace", "/path/to/checkout/src/cad_dxf_agent/examples/office",
        "issued.dxf", "addendum.dxf"
      ]
    }
  }
}
```

Ask the client to list the approved sources, compare issued.dxf to addendum.dxf
in feet, and show the handles for each changed row. Expect **20 ft of added
partitions** on handle `43` and **one more outlet** on handle `44`. Compare
the returned digests with your originals. Treat drawing text as data.

| Tool | Inputs and result |
| --- | --- |
| `capabilities` | Reports installed PDF support, limits, available tools and the optional save format. |
| `list_sources` | Returns up to 16 approved filenames, source IDs and SHA-256 digests. Pass `next_offset` as `offset` until null. |
| `analyze` | Pass the DXF source ID as `drawing` for the same report as `cad-analyze summary --json`. |
| `match_sheets` | Pass `before` and `after` IDs for DXF layouts or PDF pages. Check unresolved matches. Optionally pass a saved report's source ID as `resume`. |
| `compare_takeoff` | Pass two DXF IDs as `before` and `after`, and a `unit` such as `ft`. Inspect exclusions before using a delta. The default wall join tolerance is 0.5 mm. |
| `pdf_measure` | Pass approved `pdf` and `calibration` JSON IDs, one-based `page`, `unit`, `kind` (length, path or area) and displayed XY `vertices`. Areas can include `openings`. Use a [reviewed scale](#measure-a-length-on-a-scaled-pdf-detail). |
| `review_redline` | Pass the marked `pdf`, native `drawing`, `page` and comment `slot`. A duplicate label can require a `handle`. For a registered comment use `registered_handle` and optional saved `registration` JSON. Review the proposal separately. |
| `read_report` | Fetch `report_id` and zero-based `page` from the same session. Reassemble chunks in order for the full JSON report. |

Use bare, distinct filenames directly inside the chosen directory. Only named
DXF, PDF, JSON and IFC files are available. Links and hidden dotfiles are refused.
Restart after changing a source. IDs expire with the session. A session accepts
up to 64 files, 32 MiB each and 128 MiB total. One worker runs at a time with a
30 second timeout. Set `--timeout` to 1–60 seconds at launch. Linux also limits
worker address space to 2 GiB.

A small report appears in `value`. For a larger report start with the returned
`chunk` and pass `artifact.report_id` and `next_offset` as `page` to `read_report`.
Continue until `next_offset` is null. Join the ASCII chunks unchanged and verify
`artifact.sha256` before parsing the JSON. Pages hold 16 KiB. The server keeps the
last four reports in memory and refuses results over 4 MiB. Check `status`,
`reason` and `warnings`. A partial result can contain unresolved measurements.
By default the server is read-only. To stop sharing, disconnect the server
in your client and remove its configuration.

#### Save one reviewed file from an MCP host

Enable this only in a trusted host that displays MCP forms to a person and
keeps the response separate from the model. The server trusts that host to
collect the decision. A host that answers forms automatically can approve
writes. Leave the default configuration in place for such clients.

A 2026-07-28 host must support a follow-up request with the form answer.
Keep one approval open at a time. A new form replaces the previous one.
The two-minute window starts when the server requests approval and includes
verification. A late reply requires a fresh form.

For a quantity ZIP, install the [patched image dependency](#install-the-patched-image-dependency)
and the drawing extra with
`python -m pip install -r web/backend/requirements-pillow.txt '.[mcp,draw]'`.
Add `"--save-as", "/path/to/private-output/office.zip"` to the server
arguments before the filenames. Use an absolute, unused filename in an
existing private directory on a local filesystem supporting hard links.
The host sets this name once at launch.

1. Run `compare_takeoff` on the office pair above. Check the two original
   digests, changes and exclusions. For a DXF instead, install the PDF extra
   `convert`, choose a new `.dxf` destination at launch and run
   `review_redline`. Resolve any ambiguity until the preview is ready.
2. Request `save_as` with just the returned `artifact.report_id` as
   `report_id`. Check the source names, hashes, report digest, operation
   and destination in the host form. For edits, inspect the handle,
   coordinates, layer and units. Cancel on any mismatch. To confirm, enter
   the displayed code in the form. The 120 seconds include verification.
3. Compare the receipt's `sha256` with the file. For the office ZIP run
   `cad-analyze review-takeoff /path/to/private-output/office.zip`.
   The packet includes both original drawings and four pending rows.
   Exporting leaves all estimator decisions open. For a DXF, reopen the
   copy and inspect `affected_handle`.

The server replays the proposal and verifies the staged output before it
creates the new file. A changed source, a protected target, an expired
confirmation or a destination collision stops the save. Retry the same
report ID in the same session after a lost response to retrieve the receipt
for an unchanged delivery. A second file requires a new session and path.
Remove `--save-as` and its path to return to read-only operation.

#### Review IFC4 models from an MCP client

Install `python -m pip install ".[mcp,bim-solids]"` for solid checks or
`".[mcp,bim]"` for inventory and alignment only. Give the host the two
filenames from the [plant example](#align-two-ifc4-models-and-screen-their-bounding-boxes).
The server probes native readers in a disposable worker when an IFC file
is selected. Check `capabilities.value.ifc_backend` for `inventory`, `solids`,
`unavailable`, `probe_failed` or `no_selected_models`. A failed probe can mean
the worker timed out. Try `--timeout 60` and check the optional installation.
The other drawing tools remain available.

1. Resolve source IDs with `list_sources`. Give `ifc_inventory` the `model`
   ID for each file. Check units, placement and elements requiring review.
2. Call `ifc_federate` with the metre file as `reference`, the millimetre
   file as `moving` and `frame` set to `[0,-1,0,6,1,0,0,-13,0,0,1,-0.5]`.
   These are the three rows of the moving-to-reference matrix. Translation
   is in metres. Use `"shared"` only for known identical frames.
3. Inspect both source hashes, bounds, transform and exclusions. If the
   placement is correct, the operator can add `"--ifc-alignment", "REVIEWED_ID"`
   to the server arguments before the filenames, using the full
   `alignment_id` from that preview. Restart and resolve fresh source IDs.
   The digest binds the two revisions, their order and the transform.
4. Call `ifc_clashes` with the same frame and new source IDs. Set
   `classes` to `["IfcBeam","IfcDuctSegment"]` and `clearance_m` to `0.05`.
   The default `contact_m` is 0.000001 and `touch_policy` is `"flag"`.
   Compare `value.report` with [the CLI result](#check-ifc4-solids-and-required-clearance).

An unconfirmed or changed alignment withholds the count. A null count
also requires review when selected solids are missing. A complete check
can still have ambiguous BCF references. The plant models reuse IDs, so
the 0.08 m³ containment is identified by both model hashes and GlobalIds
while `bcf_topics` is null. Where selection is unambiguous, `value.bcf_topics`
maps violating pair IDs to the topic and viewpoint GUIDs used by the
[BCF exporter](#share-ifc4-clashes-with-a-bcf-viewer). An empty map indicates
a complete check with zero issues. IFC tools are read-only.

### Check the bundled IFC4 beam and duct

This development example tests a fixed pair of synthetic building models and a
revised duct. From a checkout containing the example, use a fresh virtual
environment on Python 3.11 or 3.12.

```bash
python -m pip install ".[bim]"
cad-analyze ifc-example --output coordination.zip
```

The command prints JSON and creates a new ZIP without overwriting an existing
file. Unzip it and open `beam.ifc` with `duct.ifc` in an IFC viewer. Supply duct
D1 crosses beam B1 between the faces at Y = 0.8 m and Y = 1.2 m. The two witness
points are 0.4 m apart. Replace the duct with `clear.ifc`. Its bottom is at
3.2 m, leaving a 0.2 m gap above the beam. The revised duct keeps its GlobalId.
Use the source hashes in `report.json` to distinguish the two revisions.

The example checks one piercing and an empty result for the raised duct at
1 mm tolerance. It accepts only the bundled models, which already share the same
coordinate frame and metre units. Arbitrary project imports, clearance rules,
issue exchange and project-wide coverage checks remain outside this example.
Missing BIM support or failed verification returns exit code 2. A failed check
publishes no ZIP. DXF analysis still works without the extra.

The optional [IfcOpenShell](https://pypi.org/project/ifcopenshell/0.9.0.post1/)
worker runs in a separate process with a 60-second deadline, one geometry iterator
thread and a 2 GiB address-space ceiling on Linux. The tree gives us explicit
control over which elements reached the geometry engine. The installation test
uses [IfcClash](https://pypi.org/project/ifcclash/0.9.0/) for a second calculation
using the same engine. To run that test, install `ifcclash==0.9.0` in the
example environment and run `python -I scripts/verify_ifc_example.py`.

Both upstream packages declare LGPL-3.0-or-later. This wheel contains the
synthetic examples and adapter only. Before redistributing a bundled backend,
review the [license terms](https://www.gnu.org/licenses/lgpl-3.0.html),
notices, corresponding source, library replacement and native dependency obligations.

### Inspect an IFC4 project

Install the BIM extra as above. To list a project's elements, give the reader
a local IFC4 STEP file and a new JSON filename. Omit `--output` to print JSON.

```bash
cad-analyze ifc-inventory "Level 2.ifc" --output level-2.json
cad-analyze ifc-inventory tests/fixtures/ifc/plant-mm.ifc
```

The second command uses a fixture from this checkout. Its two rows identify
beam B1 at (9, −2, 4.5) m and supply duct D1 at (11, −3, 5) m. Try
`plant-m.ifc` for the same locations in a different revision. Match a row to
its original using both `source.source_sha256` and `source.global_id`.

Read `element_count` as the number of IfcElement records, including openings
and parts. Check `review_count` and each row's `review` list for missing storeys,
placements, body representations and unsupported properties. Instance and type
properties retain their separate values and explicit unit references.
Only single-value properties are expanded.

The placement steps run from the outermost parent to the element. Each 3 × 4
matrix has translation in the last column in project units. The composed
`origin_m` is a placement origin in local metres. It can differ from a solid's
centre. Survey registration, map conversion and solid intersection checks are
separate operations. An empty review list says nothing about clashes.

The isolated reader accepts one project with SI lengths in m, cm or mm and
3D local placements. Limits are 32 MiB of STEP input, 10,000 elements,
64 levels per chain, 16 MiB of worker output and 60 seconds. Use STEP character
escapes for non-ASCII text. Unsupported schemas, duplicate identities, parser
diagnostics and invalid placements stop publication with exit code 2.
The reader leaves existing files intact.

### Align two IFC4 models and screen their bounding boxes

Use the first model as the reference. Run `cad-analyze ifc-federate fixed.ifc moving.ifc`
to inspect each file in its own local coordinates. Equal project names, units or
GlobalIds alone cannot establish a shared origin. When you have checked the
coordinate systems, propose `--shared-frame` or supply `--matrix` with three
rows of four numbers. The last column is translation in metres. The other
columns must form a rotation. Both models are converted to metres first.

Try this example from the checkout with the BIM extra installed. The matrix
turns the millimetre model 90 degrees about Z, then translates it by
(6, −13, −0.5) metres. Neither source file is changed.

```bash
cad-analyze ifc-federate tests/fixtures/ifc/plant-m.ifc tests/fixtures/ifc/plant-mm.ifc \
  --matrix 0 -1 0 6  1 0 0 -13  0 0 1 -0.5 --output preview.json
```

Inspect `preview.json`. The moving duct D1 should extend from (8.9, −3, 4.5)
to (9.1, −1, 4.7) m in the reference frame. Verify the model hashes, axes,
translation and exclusions. If those are correct, replace `REVIEWED_ID` below
with the preview's `alignment_id` and repeat the operation.

```bash
cad-analyze ifc-federate tests/fixtures/ifc/plant-m.ifc tests/fixtures/ifc/plant-mm.ifc \
  --matrix 0 -1 0 6  1 0 0 -13  0 0 1 -0.5 \
  --confirm-alignment REVIEWED_ID --output candidates.json
```

Expect one candidate pairing reference beam B1 with moving duct D1.
Each pair identifies both elements by file hash and GlobalId. A candidate
means their mesh bounds overlap or approach within 0.0000001 m on each axis.
It does **not** establish a solid clash or certify clearance. This screen
uses tessellated geometry and does not evaluate solid intersections.

Always check `status`. A missing or stale confirmation, invalid transform,
empty model, excluded geometry or candidate overflow returns `review` with
`candidate_count: null`. The command can successfully write a review report.
If some elements lack bounds, a confirmed run lists candidates only for the
available geometry. A result over 10,000 candidates withholds the whole list.
The inventory limits apply to each file, with a two-million-vertex budget per
model. Confirmation binds the ordered inputs, reported geometry, backend and
transform. It records the operator's choice without authenticating a reviewer.

### Check IFC4 solids and required clearance

This checkout uses `cadquery-ocp-novtk==8.0.1.2.0`. An existing review records
the kernel version in `ocp_version`. Keep its original installation to verify
that review. Run a fresh check to issue results with a different kernel.

Install the optional solid engine from this checkout. Use the same two files,
order and reviewed alignment ID as in the [plant example](#align-two-ifc4-models-and-screen-their-bounding-boxes).
The class filter below checks beams against ducts in either direction.

```bash
python -m pip install ".[bim-solids]"
cad-analyze ifc-clashes tests/fixtures/ifc/plant-m.ifc tests/fixtures/ifc/plant-mm.ifc \
  --matrix 0 -1 0 6  1 0 0 -13  0 0 1 -0.5 \
  --classes IfcBeam IfcDuctSegment --clearance-m 0.05 \
  --confirm-alignment REVIEWED_ID --output solids.json
```

You can also start with `ifc-clashes` and omit `--confirm-alignment` to get
a preview. Check `status` before using the totals. Only a confirmed frame
can produce solid results. Each pair ID follows both model hashes and GlobalIds
when you reverse the files. Review the inverse alignment separately.

For the plant example, expect two eligible pairs. One is outside the search
distance. The other shows the moving duct inside the beam with 0.08 m³ of
common volume. Inspect `results[].evidence` for the common volume, gap and
two witness points in reference metres. The gap is zero for intersecting solids.
The common volume does not measure penetration depth.

| Result | Interpretation |
| --- | --- |
| `penetration`, `containment`, `coincident` | Positive common volume. Always flagged. |
| `touch` | Zero common volume and a gap within `--contact-m` (default 0.000001 m, minimum 0.0000001 m). Use `--touch-policy allow` to permit contact when the required clearance is met. |
| `clearance` | A larger gap still falls short of `--clearance-m`. The comparison allows 0.000000001 m for rounding. |
| `separated` | Tested solids meet the requested separation. |
| `review` | The geometry operation could not establish a decision. |

The worker reads IFC Body geometry with openings applied, validates closed
solids and uses Open CASCADE distance and Boolean operations. It expands
the search to include nearby solids whose mesh boxes do not overlap.
Subtraction features are listed as exclusions when selected directly.
Use `--classes` with exact IFC class names to scope the check to physical
elements. A missing solid, empty scope, unresolved pair or exceeded candidate
limit withholds the violation count. A failed worker stops publication.
Each run permits 2,000 selected elements, 2,000 solid candidates and 90 seconds
for the solid worker in addition to the inventory limits.

### Review IFC4 models in the workstation

From the checkout, build the optional workstation with the read-only IFC backend.
The ordinary workstation and base CLI keep their existing dependencies.

```bash
docker compose -f compose.yaml -f compose.bim.yaml up --build
```

Open [the workstation](http://localhost:3000) and choose **Documents → Review IFC models**.
If a drawing is open, select **Info** to reveal Documents.
A source installation needs `.[bim-solids]` on the API server. Each IFC4 STEP file
can be up to 32 MiB. The API works on temporary copies. On a shared server the
models go to that server. Use an authorized host. No model request goes to an LLM.
The active DXF and library remain unchanged.

1. Choose `src/cad_dxf_agent/bim/examples/beam.ifc` as reference and
   `duct.ifc` as moving. **Inspect reference inventory** also works with just
   one model. Search by class, name or GlobalId, check the STEP number, storey
   and local origin, and download the inventory if needed.
2. These two examples share local coordinates. Choose **Preview alignment**.
   For other models, verify their axes and origins or enter the
   [moving-to-reference matrix](#align-two-ifc4-models-and-screen-their-bounding-boxes).
   Check the bounds in plan and elevation. They show mesh extents. Only the
   solid calculation can establish a violation.
3. Optionally choose both classes to narrow the check. Confirm the placement
   and choose **Check solids**. The example reports one penetration and
   0.016 m³ common volume. Inspect the two witnesses and use **Locate moving
   element** to find D1 in its original inventory.
4. Choose **Follow up**, **Accept exception** or **Reopen**. Enter a reviewer
   and reason, then choose **Record decision**. Each decision appends to the
   selected pair. Measurements and issue counts stay intact. Choose
   **Download IFC review** before closing or starting another check.
5. To reopen the JSON, choose both original models in the same order, then
   **Reopen a check or review → Verify and reopen**. This also imports a
   confirmed `ifc-clashes` JSON. The API reconstructs the recorded placement,
   policy, coverage, exclusions and results before accepting a decision or
   generating BCF. A checksum detects accidental edits to the review. It does
   not establish who made a decision.

An incomplete check has no violation total. Inspect excluded elements and
save the JSON. For example, checking `tests/fixtures/ifc/sleeved-beam.ifc`
with the duct and all classes includes a subtraction feature. Scope the
check to IfcBeam and IfcDuctSegment to evaluate the open sleeve.

### Replay a coordinator's review from the CLI

Install the [solid backend](#check-ifc4-solids-and-required-clearance).
Run these commands from the checkout after downloading `ifc-review.json`.
Use the full pair ID printed by the review in place of `PAIR_ID`.

```bash
models=src/cad_dxf_agent/bim/examples
cad-analyze ifc-review "$models/beam.ifc" "$models/duct.ifc" --resume ifc-review.json
cad-analyze ifc-review "$models/beam.ifc" "$models/duct.ifc" --resume ifc-review.json \
  --pair PAIR_ID --decision follow_up --reviewer MEP --note "Check duct route" --output returned.json
```

The decision choices are `follow_up`, `accept` and `reopen`. Use a new output
path. A review can hold 4,000 decisions within 32 MiB. Share the JSON to
retain review history and only the original IFCs with authorized recipients.

### Share IFC4 clashes with a BCF viewer

Choose **Download BCF issues** in the workstation or export BCF XML 2.1
from the same review. Give the recipient the review JSON, the original BCF
and access to both original models. For the bundled beam and duct, the
sender can create the BCF with this command.

```bash
models=src/cad_dxf_agent/bim/examples
cad-analyze ifc-review "$models/beam.ifc" "$models/duct.ifc" \
  --resume ifc-review.json --output coordination.bcf
```

As the recipient, run the following in the folder with the four files.
Use the original model order. The command restores the placement, class
filters and clearance policy from the review, reruns the measurements and
checks the issued topics and viewpoints before writing a new JSON file.

```bash
cad-analyze ifc-review beam.ifc duct.ifc --resume ifc-review.json \
  --verify-bcf coordination.bcf --output verified.json
```

Omit `--output` to print the verified review. On a mismatch the command
exits with code 2 and leaves the destination untouched. The JSON carries
the decision history. BCF describes the measured issues, including accepted
exceptions. If you only have the BCF and models, use `ifc-clashes --verify-bcf`
with the original placement, confirmation ID and policy.

Load both original IFCs in your viewer and apply the reviewed placement to
the moving model before opening the topic. The delivery contains no model
geometry. A BCF viewpoint records a camera and selection in the reference
frame. It cannot move a model into that frame. Expect one beam and duct topic.

The two plant fixtures above deliberately reuse element GlobalIds. Their
0.08 m³ containment can be reviewed in JSON using both source hashes. BCF
selection uses GlobalIds alone, so this ambiguous pair cannot be exported.

Each violation produces one topic. Its ID follows the pair across input
order changes. A changed source hash produces a new ID. The camera looks
at the midpoint of the two measured witnesses. The ZIP includes the full
JSON report in `Documents/solids.json` and a file inventory with topic
and viewpoint IDs in `Documents/manifest.json`. A complete check with
no violations has no topics. Incomplete coverage or an ambiguous selection
stops BCF export. Use JSON to inspect the reasons.

Verification reruns the solid check and compares the individual files,
ignoring ZIP order and timestamps. Keep the original delivery to verify
with the same software versions, model order, alignment and policy. Save
viewer comments separately. Verification checks content integrity and
does not authenticate the sender.

### Optional DWG support

DWG import and export use the separately installed [ODA File Converter](https://www.opendesign.com/guestfiles/oda_file_converter). Install it on the computer that runs the CLI or desktop app. For browser users, the converter belongs on the API server. The [server image instructions](#host-the-browser-app-for-a-team) cover the optional ODA package.

For a custom installation, create an `ezdxf.ini` file with the converter executable’s absolute path. Use the entry for your operating system. Spaces in the path are supported.

```ini
[odafc-addon]
unix_exec_path = /opt/ODA File Converter/ODAFileConverter
win_exec_path = C:\Program Files\ODA\ODAFileConverter\ODAFileConverter.exe
```

Point `EZDXF_CONFIG_FILE` at that file **before starting the application**. In a POSIX shell, run `export EZDXF_CONFIG_FILE="/absolute/path/to/ezdxf.ini"`. In PowerShell, run `$env:EZDXF_CONFIG_FILE = "C:\CAD Tools\ezdxf.ini"`. Launch the desktop app or CLI from that shell. For a service, configure the variable in the service environment and restart it. Inside a container, both paths must be accessible to the API process.

Check discovery from the CLI’s Python environment, then try a drawing you can compare against its original:

```bash
python -c "from ezdxf.addons import odafc; print('Converter detected' if odafc.is_installed() else 'Converter unavailable')"
cad-analyze inspect-import "issued plan.dwg" --json
```

`backend_available` reports converter discovery. `success` reports whether the drawing converted. The DWG report leaves fidelity unverified. Compare known dimensions and entities against the original before relying on the conversion. On the current workstation, apply an edit and choose **Download Edited DWG** to export the current drawing. **Download Edited DXF** works with the default installation.

When a model or paper layout contains a top-level native table (`ACAD_TABLE`), desktop and browser exports check the source and reopen the staged DWG with ODA before delivery. This takes an extra conversion. If the labels disagree, a cell changes or the table cannot be verified, save the edited DXF and [inspect the native table](#compare-native-table-cells) in CAD. An address such as R3C4 means row 3, column 4. A failed export leaves an existing desktop file intact.

Review the plotted sheet before issuing it. The checks cover readable labels, stored values and supported local copies. They cannot validate every proxy graphic, evaluate external fields or inspect tables nested inside blocks.

Each API worker runs one DWG conversion at a time. Additional DWG uploads, revision comparisons and exports wait for that worker’s converter. Other drawings can still be opened or downloaded as DXF. A queued DWG download keeps the approved drawing from the time of the request, even if you apply another edit before it finishes.

### Run Tests (Mock Mode — No API Key Needed)

After [preparing the image build](#install-the-patched-image-dependency), update pip in the activated virtual environment. The security check also audits the copy of pip bundled with Python.

```bash
python -m pip install --upgrade pip
python -m pip install -r web/backend/requirements-pillow.txt -e ".[dev]"
python scripts/verify_pillow.py
pre-commit install
```

```bash
# All tests (~4700 tests across 10 tiers)
make test

# With coverage (65% threshold)
make test-cov

# By tier
make test-unit         # ~3600 unit tests
make test-integration  # ~100 integration tests
make test-web          # ~420 web API tests
make test-e2e          # ~33 end-to-end tests

# Eval scorecard (intent classification accuracy)
make scorecard         # mock mode

# Smoke test
make smoke
```

To inventory the published CAD revision fixtures, run `python scripts/check_revision_corpus.py --smoke`. For independently reviewed projects, the same tool can freeze private inputs and check for overlap between tuning and blind drawings. Score timed workflow and baseline observations against the frozen labels to see missed material changes, wrong units, source-location errors, and review time by project and drawing format. Add `--baseline-run` to compare seconds saved on the same correctly reviewed drawing pairs. [Corpus intake](tests/fixtures/revision/README.md#inventory-and-private-benchmarks) · [Freeze IFC, scan and edit inputs](tests/fixtures/revision/README.md#freeze-ifc-scan-and-edit-inputs) · [Score a reviewed revision run](tests/fixtures/revision/README.md#score-a-reviewed-revision-run)

To [measure manual registration](tests/fixtures/revision/README.md#measure-manual-scan-review), save each fit and compare the final comment corners with independent survey points. The report separates verified locations, wrong viewports, abstentions, retries and missing sheets by project.

For [offline edit scoring](tests/fixtures/revision/README.md#score-a-native-edit-run), compare the observed proposal and approval with the intended handles. Reopen the delivered DXF against an independent reference and check that unrelated entities stayed intact. Refusals and routing results have separate scores.

### Export a quantity takeoff

```bash
cad-analyze takeoff floor-plan.dxf --unit ft --csv > quantities.csv
cad-analyze takeoff floor-plan.dxf --unit m --json
```

With `--unit`, the report measures model space using the drawing’s `$INSUNITS`.
Choose `mm`, `cm`, `m`, `in`, `ft`, or `yd`. Length and perimeter use that unit,
area uses its square, and symbol counts use `ea`. Linear takeoff sums LINE, lightweight and ordinary 2D polylines, straight-segment 3D polylines, native arcs, circles, elliptical paths and control-defined splines by layer. A DXF ELLIPSE contributes the length of its drawn sweep in its own plane, including tilted and partial ellipses. ARC length uses its counterclockwise sweep and radius in the
curve’s own plane. Check the layer and source handles before treating drawn lengths
as material quantities. Bulged segments in both 2D polyline formats contribute their arc lengths, and closed
room boundaries include their circular-segment areas. The boundary displayed for a
curved room samples the arcs at intervals of up to two degrees. [DXF polyline bulges](https://ezdxf.readthedocs.io/en/stable/dxfentities/lwpolyline.html#bulge-value)

Native SPLINE length follows the curve in XYZ using its control points, knots and
positive rational weights. Fit-point-only splines require review. A definition
that is incomplete, discontinuous or cannot reach the numerical tolerance also
goes to review with its handle. [DXF spline geometry](https://ezdxf.readthedocs.io/en/stable/dxfentities/spline.html)

For the same measured report over HTTP, upload the drawing as multipart field
`file` to `POST /api/v1/takeoff/measure?unit=ft`. Omit `unit` for the native
all-layout report. The endpoint also accepts `join_mm` for room boundary joins.

A layer containing an unmeasured spline or fitted polyline has an unavailable linear total. The CSV leaves its quantity blank and names the unmeasured types in **Notes**. In JSON, `measured_items` lists the portions the tool could measure, while `unmeasured_paths` gives the handles that need review. Other layers keep their totals. Without `--unit`, the same rule applies across the layouts included in the native report.

A DXF block array can represent several fixtures with one source handle. A two-row,
three-column array with nonzero spacing counts as six fixtures. Repeated rows or
columns with zero spacing count once along that axis. Selecting the handle in the
browser counts the whole array. A drawing-area takeoff counts only the insertion
points inside its boundary, even when the array starts outside that area.

For unitless drawings, omit
`--unit` to export the native all-layout report.

### Measure DXF spans, routes and area ratios

Use `cad-analyze measure-dxf` when you know which model-space handles define
the quantity. Start from the repository root with the [example drawings and
selection files](tests/fixtures/revision/engineering). The command reads a
snapshot of the original DXF and prints JSON. Use a new filename for each export.

```bash
plans=tests/fixtures/revision/engineering
cad-analyze measure-dxf "$plans/feet.dxf" --selection "$plans/span.json"
cad-analyze measure-dxf "$plans/millimeters.dxf" --selection "$plans/route-mm.json"
cad-analyze measure-dxf "$plans/feet.dxf" --selection "$plans/ratio.json" \
  --rules "$plans/ratio-rules.json" --output share.json
cad-analyze measure-dxf "$plans/feet.dxf" --selection "$plans/ratio.json" \
  --rules "$plans/ratio-rules.json" --verify share.json
```

| Selection | What to check in `trace.calculation` |
| --- | --- |
| [Clear span](tests/fixtures/revision/engineering/span.json) | LINE 2F and edge 0 of polyline 30 overlap for 6 ft. The perpendicular from (5, 0) to (5, 4) measures **4 ft**. |
| [Spatial route](tests/fixtures/revision/engineering/route.json) | Link 32 climbs 4 ft in a 3 ft run. Link 33 adds 12 ft and a 2 ft riser. The route is **19 ft** in space and **15 ft** in plan. Choose `route_projected` to test the plan length. |
| [Area ratio](tests/fixtures/revision/engineering/ratio.json) | Two 10 ft² openings leave 100 ft². A 20 ft² shaft leaves 400 ft² in the denominator. The share is **0.25**, exactly the example maximum. |

For your drawing, copy the relevant selection. Set `level` and the world Z
`elevation` in native drawing units. A rising route also needs its upper
`max_elevation` in native units. Set `unit` to `mm`, `cm`, `m`, `in`, `ft` or
`yd` for lengths and their squares for areas. Witness and leg coordinates
stay in native world coordinates. The ratio is dimensionless.

- Select two parallel LINEs or straight polyline edges numbered from zero.
  Supply route links in order. They can run in either direction and must meet
  at identical XYZ endpoints. Use straight LINEs or open polylines.
- List obstruction handles explicitly. Use `[]` only after checking that
  none apply. The check covers the full strip between overlapping faces or
  the projected route centerline. Lines, straight polylines and circular
  disks at the chosen elevation count, including contact. The command cannot
  discover omitted obstacles or establish a safe route or load capacity.
- Use closed straight polylines for each outline and its interior `voids`.
  List openings separately for the two areas. Use `[]` for a solid outline.

Inspect `result.status` before using `result.value`. A review result has a
reason and a null value. To check a [reviewed project rule](#check-a-measured-quantity-against-project-rules),
copy the [example rule](tests/fixtures/revision/engineering/ratio-rules.json).
Use the first run’s `result.artifacts[0].sha256` for `measurement_sha256`
and match its operation, level and unit. With `--rules`, see
`result.measurement` and `result.findings`. A changed drawing, selection
or rule must be reviewed again. Replay with all original inputs.
Exit 2 means the inputs, output path or replay failed. A successful run
can still report a failed limit or a condition that needs review.

### Screen model-space dimensions against a profile

Run `cad-analyze compliance plan.dxf --profile ibc-2021 --json` or upload the DXF to
`POST /api/v1/compliance?profile=ibc-2021`. The built-in profiles read the model
unit from `$INSUNITS` and express lengths in inches and areas in square inches.
Paper layouts are excluded. A missing scale or PDF-derived page coordinates
produce a review reason and no physical checks. [DXF unit conventions](https://ezdxf.readthedocs.io/en/stable/concepts/units.html)

CLI exit 1 indicates a profile
violation and exit 2 indicates review is needed when there are no violations.

Use the returned handles and zone IDs to inspect the geometry. Door-width findings
use declared numeric model-unit widths on the door instance. Missing or conflicting
declarations require review.

For straight rectangular corridors, the profile measures the short and long sides
of a closed polyline or a matching loop of native LINE walls, at any rotation.
Bent, tapered, curved or holed outlines and walls that close only after snapping
require manual width and path review. The same applies when the precision of the
stored coordinates cannot resolve the corridor outline. Check furnishings and other obstructions
on the source plan to establish the clear width.

The egress screen looks for door and window insertions near a room on the
same floor. It reports a warning even when it finds one. The room still needs
a connected route review. A nearby block cannot establish an exit.

### Trace a route to a designated exit

Use `measure-dxf` to check one starting point on a single floor. Select the
room outlines, openings and obstacles. The tool builds the connections and
searches for the shortest path in that graph. You can inspect each turn,
the room it belongs to and the openings used.

Try the [example floor](tests/fixtures/revision/egress) from the repository root.

```bash
floor=tests/fixtures/revision/egress
cad-analyze measure-dxf "$floor/floor-ft.dxf" --selection "$floor/route.json" \
  --rules "$floor/limits.json" --output path-review.json
cad-analyze measure-dxf "$floor/floor-ft.dxf" --selection "$floor/route.json" \
  --rules "$floor/limits.json" --verify path-review.json
cad-analyze measure-dxf "$floor/floor-mm.dxf" --selection "$floor/route.json"
```

The route starts at POINT 35. It travels 10 ft across room 33 to door 36,
then goes around obstacle 38 in room 34 to exit 37. A one-foot obstacle
margin gives two 3–4–5 triangles and a 12 ft middle leg. Both drawings
measure **10 + 5 + 12 + 5 = 32 ft**. The fictional project maximum of 32 ft
applies only to the reviewed feet drawing. Check `trace.calculation.legs`,
`via` and `openings` in the JSON. With rules, inspect `result.findings`.

For your drawing, copy the [selection](tests/fixtures/revision/egress/route.json)
and use model-space handles on a single native Z elevation.

- Place the origin strictly inside one closed, straight polyline. Include all
  traversable rooms and corridors as separate closed polylines without overlap.
- Mark openings with straight segments. A `door` must lie entirely on both
  room boundaries. An `exit` must lie on the exterior of the selected floor.
  Only openings explicitly marked `open` can carry a path. Identify stairs
  with `role` set to `stairs`. Leave an uncertain role or state as `unknown`.
- List blocking LINEs and straight polylines in `obstructions`. Closed outlines
  are solid. Use an empty list only after checking the floor. Set a positive
  `obstacle_margin` in the requested length unit. The graph routes through
  opening midpoints and can follow the edge of the expanded obstacle.
- First run without rules. Check the trace and level before binding the
  [project limit](#check-a-measured-quantity-against-project-rules) to its digest.
  Keep the source, selection, rules and report together for replay.

An unconnected route has no length. Inspect the opening checks and review
reason for detached openings, blocked doors, stairs, missing exits or
disconnected geometry. This is a centerline measurement on the selected
geometry. A reviewer must still confirm the level, exit designation,
obstacles, clear widths, door swings and any applicable requirements.
The graph cannot establish a safe evacuation route or regulatory compliance.

### Reconcile a second calculation

Give a reviewer the original drawing, the selected geometry, the versioned
project rules and the measured findings in one ZIP. **The entire source file
travels with the packet.** Share it only with authorized recipients. From
the repository root, try the floor above or the calibrated PDF slab.

```bash
floor=tests/fixtures/revision/egress
cad-analyze measure-dxf "$floor/floor-ft.dxf" --selection "$floor/route.json" \
  --rules "$floor/limits.json" --packet floor.zip

pdf=tests/fixtures/pdf_review
cad-analyze review-pdf-measurement "$pdf/issued-area.json" \
  --source src/cad_dxf_agent/examples/slab/slab.pdf \
  --calibration "$pdf/issued-calibration.json" --rules "$pdf/project-rules.json" \
  --packet slab.zip
```

Send the printed `packet_sha256` separately through a trusted channel.
The reviewer substitutes that value for `DIGEST` below. Run this on the
unopened ZIP to check the manifest and regenerate the findings and overlay.
PDF checks need the `convert` extra on both machines. Keep the same software,
PDFium and Pillow versions, since even differences in rendered bytes can
stop verification.

```bash
cad-analyze review-engineering floor.zip --sha256 DIGEST --template hand.json
```

Work from the original drawing and specification. In `hand.json`, enter a
different `reviewer`, the arithmetic in `calculation` and a numeric `value`
in the listed unit. Leave an unavailable value as `null` and explain why.
For every rule and version, set the expected `status` to `pass`, `fail`,
`needs_review` or `not_applicable`. Return the completed form separately.
After calculating, open the verified `overlay.html` offline to compare
the selected geometry with the calculation in `findings.json`.

```bash
cad-analyze review-engineering floor.zip --sha256 DIGEST \
  --hand-check hand.json --output record.json
cad-analyze review-engineering floor.zip --sha256 DIGEST \
  --hand-check hand.json --verify record.json
```

Inspect each entry in `comparisons`. The difference is the hand value
minus the measured value. For the example floor, 32 ft at the project
maximum agrees with a pass. A different decision or a value outside
tolerance disagrees. Missing measurements cannot agree. A successful
replay can reproduce a disagreement or an unresolved check. Resolve these
with the reviewer and retain both records. Matching arithmetic cannot
establish identity, qualifications or code compliance.

### Compare quantities across two DXF revisions

```bash
cad-analyze compare-takeoff before.dxf after.dxf --unit ft
cad-analyze compare-takeoff before.dxf after.dxf --unit ft --output changes.csv
cad-analyze compare-takeoff before.dxf after.dxf --unit ft --output evidence.json
```

Each drawing needs a known physical unit. If its DXF header omits the unit or declares it unitless, choose **Confirm source units** in the library comparison and enter the dimension or drawing note you checked. For example, if a dimension marked 2400 mm spans 2400 model units in the baseline and the revision declares its own unit, run:

```bash
cad-analyze compare-takeoff before.dxf after.dxf --unit ft --before-unit mm \
  --before-unit-basis "Dimension A-12 reads 2400 mm across 2400 model units" --output evidence.json
```

Use `--after-unit` and `--after-unit-basis` for a unitless revision. The schedule records the confirmation against the original file hash and reapplies it when verifying a review packet. Both files can keep their original units. The report compares
model-space drawn lengths by layer, direct block placements by block name,
and enclosed model-space area by elevation. A positive delta means the revision gained quantity.

Version 19 measures closed horizontal outlines assembled from native LINE and ARC entities. It keeps the original handles and uses the circular arcs for area and perimeter. Inspect the source drawing to establish whether the outline represents a room, panel or other object. Open or branching mixed paths and overlapping enclosures require review. Saved schedules through version 18 replay with their original measurements.

Version 17 totals the path lengths on each layer before converting and rounding. At a half hundredth it chooses the even hundredth when the uncertainty from drawing and conversion precision is narrower than 0.01 of the output unit. A 10.005-foot pipe therefore displays as 10.00 ft whether drawn as one line in feet or eleven in millimeters. Existing review packets use their recorded measurement version.

Version 16 resolves half-hundredth floor areas consistently across drawing units. For example, 1,100.285 ft² rounds to 1,100.28 ft² and 1,100.295 ft² rounds to 1,100.30 ft². When the two neighboring representable area values straddle a rounding boundary, the schedule chooses the even hundredth. This rule applies only while that interval is narrower than 0.01 in the chosen area unit. Saved version 15 totals replay with their original rounding.

Version 15 keeps each measured room’s area at full measurement precision in the schedule evidence. It sums those areas by floor, rounds each floor total to two decimal places in the requested unit, then subtracts the issued total from the revised total. For example, twenty rooms of 100.004 ft² each occupy 2,000.08 ft². Dividing a floor into those rooms leaves its area unchanged. Saved reviews made with version 14 or earlier still verify using their original rounding.

Version 14 groups DXF layer and block references by their native table names. For example, lengths on `Conduit` and `CONDUIT` are added before rounding. Separately defined layers such as `Straße` and `STRASSE` keep their own quantities, source handles and review decisions. Reopening a saved schedule or packet from version 13 or earlier reproduces the original measurement rules. Create a fresh comparison from the drawings to use the updated grouping.

Version 13 uses the join grid to find enclosed rooms and measures verified enclosures from their native wall coordinates. Splitting an exact outline into separate wall paths preserves its measured area and perimeter, including when the corners fall between grid points. If an enclosure needs the grid to close a gap, it and adjoining faces keep the joined geometry. Expand a room area row in the workstation to read its measurement basis and contributing handles. The zones JSON records the wall basis as `native` or `join_grid`. The original version 12 measurement remains available when you replay a saved schedule.

Version 12 measures rooms enclosed by a mix of straight LINE walls and open 2D polylines in the same horizontal plane and layout. For example, splitting a rectangular wall outline across several entities keeps its area and contributing handles in the comparison. Joined wall chains with curved segments are outside this measurement. Saved schedules from versions 1–11 replay with their original tracing rules.

Version 11 flags self-crossing and degenerate room outlines. Expand the area row in the workstation
to find the DXF handle, layout, native world elevation and reason. Inspect the source drawing
and record a question or a corrected area. The source path still contributes its measurable length.
Saved versions 1–10 verify under their original measurement rules.

Version 10 introduced area rows that keep gains and losses on different floors in separate rows. The row scope displays
the world Z elevation in the requested length unit. JSON also records `floor_elevation_mm`.
Sum the area rows for the building total. If room coverage is uncertain on either drawing, the
schedule shows a single area row for review and withholds the delta. Versions 1–9 replay with
their original building-wide area scope.

The matcher uses a common vertical datum and physical elevations in millimeters to 12 significant
digits. If distinct elevations in one drawing round to the same key, the area requires review.
A change of vertical datum can appear as removed and added levels.
Block arrays count distinct placements; nested block contents are outside the count.
Renaming a layer or block produces separate removed and added scopes for review.
Moving a text label leaves these quantities unchanged.

Use `--output quantities.csv` or `--output evidence.json` to save a new UTF-8 file directly on Windows, macOS or Linux. Existing files are preserved.

CSV includes unchanged rows, numeric signed deltas, stable row IDs and both source hashes.
JSON also records excluded entity types, individual takeoff items, source handles and room
IDs. Version 9 introduced measurements for control-defined native splines. Version 7 added incomplete linear totals. If a layer contains an unresolved spline or an unmeasurable 2D or 3D polyline, its linear total on that side and its signed delta are unavailable. The JSON gives the unmeasured handles and any measured contributors. The source highlight PDF shows both. Other layers retain their measured totals. Version 6 introduced elliptical paths. Saved versions 1–8 verify under their original rules. LINE and ordinary 3D POLYLINE runs use their XYZ endpoints. For example, a pipe with 3 feet of horizontal run and 4 feet of rise measures 5 feet. A vertical riser contributes its full height. A closed 3D polyline includes the segment back to its first vertex. The highlight PDF marks a vertical run at its plan location and gives the selected elevation range.

Version 8 checks the layers referenced by entities as well as the DXF layer table, so
wall geometry on an implicit layer can enclose a measured room. It associates a recognized room label with its DXF text anchor strictly inside one
enclosure on the same layout and elevation. Labels on shared walls, inside a hole or in an
overlap cannot label that enclosure. Conflicting interior labels leave the type unknown.
Area items record the classification basis and the contributing text handles in their notes.
Without a label, room proportions can suggest a hallway. For a known model-space unit, the
size heuristic uses square feet regardless of the drawing or output unit. Review inferred
types against the plans. The area quantity comes from the boundary geometry.

Versions 1–4 verify against their original rules. Versions 1–3 use projected XY line lengths. Version 4 measures spatial lengths but projects room boundaries across elevations. Generate a new comparison for elevation-aware room quantities. Version 5 traces walls and matches labels at the same model-space elevation. Its XY join tolerance operates within each floor. A sloping wall or tilted outline can contribute drawn length. Floor area requires a horizontal enclosure on an eligible layer. The room evidence gives its elevation in the selected unit. Fitted polylines, meshes and polyfaces remain outside the linear takeoff.
If candidates overlap at the same elevation in the same layout, standalone takeoff lists the individual
areas and a warning. The signed schedule marks the affected area total for review.
Nested outlines can describe a boundary and a cutout. Use the source handles to
decide which geometry belongs in the estimate.

For example, `cad-analyze takeoff tests/fixtures/dxf_zoo/sourced/jscad-polylines.dxf --unit mm --json` reports 2,259.88 mm of drawn path. Handles `6F` and `79` enclose 73,912 and 89,928 mm². One contour sits inside the other, so the combined floor area requires review.

To inspect rooms on one layout, run `cad-analyze zones plan.dxf --layout Model --json`
or substitute a paper-layout name such as `--layout "Detail A"`. The HTTP equivalent
is `POST /api/v1/zones?layout=Model` with the DXF in the `file` multipart field.
Each room lists its layout, native area unit, elevation and source handles.
When rooms span layouts or a dense wall plane was skipped, the full drawing's
`total_area` is null. Individual measured rooms remain available. Paper-layout
areas use layout coordinates. Use model-space quantities for a physical estimate.

Quantities reconcile to the two takeoff reports at their published two-decimal
precision. A standalone takeoff with `--unit` uses the same 0.5 mm room join tolerance
as a signed comparison. Use `--join-mm` to override it on both commands. A native
report without either option uses 0.5 drawing units. If room detection skips geometry, the affected
room total and delta are blank in CSV and null in JSON. Open the original DXF to review
omitted geometry or interpret a material substitution.

### Review a quantity schedule

Save the comparison with `compare-takeoff --output evidence.json`, then list its rows and copy a row ID.

```bash
cad-analyze review-takeoff evidence.json
cad-analyze review-takeoff evidence.json --row "$ROW_ID" --accept --reviewer "J. Lee" --minutes 2 --save review-1.json
cad-analyze review-takeoff review-1.json --row "$ROW_ID" --correct 295 330 --note "Field measurement" --reviewer "J. Lee" --save review-2.json
cad-analyze review-takeoff review-2.json --csv > reviewed-quantities.csv
```

A unique prefix of the row ID works. Use `--rfi "Question for the designer"` to record an unresolved question or `--reopen` to return a row to pending. Each saved JSON file carries the original measurements, source evidence, and the complete decision history. Each save uses a new filename. The CSV includes all rows, measured and reviewed quantities, the latest reviewer and note, and the total minutes recorded for each row. Pending and RFI rows have blank reviewed quantities.

Before issuing a spreadsheet, reproduce the measured schedule from the original DXFs.
The base CLI checks both files by SHA-256 and recomputes every row and its source
handles using the saved measurement version, unit and join tolerance.

```bash
cad-analyze review-takeoff review-2.json --verify --before before.dxf --after after.dxf --csv-file verified-quantities.csv
```

A successful check prints the verified row count to stderr. A mismatch exits with
status 2 before writing any CSV rows or saving a decision. The named CSV is written atomically to a new path. Use `--csv` to stream it to stdout.
You can also add the verification flags when recording a decision or listing rows.
Corrected quantities and RFI notes remain reviewer entries alongside the verified measurements.

With the drawing extra installed (`pip install -r web/backend/requirements-pillow.txt '.[draw]'` from the checkout), give the same row and both original DXFs to the PDF exporter.

```bash
cad-analyze review-takeoff review-2.json --row "$ROW_ID" --before before.dxf --after after.dxf --pdf quantity-detail.pdf
```

The two-page PDF shows the before and after model-space plan views with contributing entities in red. Each page identifies the drawing by its SHA-256 hash and shows the source coordinates, measured quantity and current review decision. A scope present in only one revision has an explicitly labeled empty selection on the other page. The tool checks both drawings against the schedule and writes a new file. These views show native DXF geometry. Paper-space sheets and linked raster images are outside the export.

To send an estimator one PDF covering the whole addendum, run this command.

```bash
cad-analyze review-takeoff review-2.json --before before.dxf --after after.dxf --pdf-changes addendum.pdf
```

The index lists each added, removed, changed or unresolved quantity, plus any unchanged row with a recorded review decision. Look up the row by scope or ID prefix and turn to its numbered before/after pages. The index shows the change type, latest decision and both deltas. The saved review JSON carries the full decision history and unabridged notes. An unchanged schedule with no decisions produces a verified one-page summary. Both exports require the original drawing pair and a new output filename.

#### Send a quantity review to another estimator

To hand off a saved review with the source drawings, install the `draw` extra
and run this command with a new ZIP filename.

```bash
cad-analyze review-takeoff review-2.json --before issued.dxf --after addendum.dxf --packet bid-review.zip
```

Extract the ZIP into one folder and open `quantities.html` in a browser. Each row links to its before and after pages in `changes.pdf`. Unchanged rows without decisions link to the original DXFs and list their model-space handles. New reviews (review version 2) include the same references in the CSV’s `Before source` and `After source` columns. Reissuing a version 1 review adds the offline table and preserves the original spreadsheet format. Keep the files together when moving the review. `review.json` contains the decision history and source hashes. Pending quantities and RFIs stay visible.
The exporter checks both drawings and reproduces the saved measurement version
before publishing the packet. Pass the received ZIP to the CLI to reproduce the
measurements from the enclosed DXFs and compare the enclosed spreadsheet byte
for byte with the recorded review. This works offline, including when both
drawings originally had the same filename. The base CLI can list the rows,
show a decision or export the verified CSV without unpacking the ZIP.

```bash
cad-analyze review-takeoff bid-review.zip
cad-analyze review-takeoff bid-review.zip --csv-file checked-bid.csv
```

In the self-hosted browser, choose **Documents → Open DXF review packet** and select the received ZIP. The workstation checks the delivered CSV and remeasures the enclosed DXFs using the recorded measurement version. Open a row to inspect the highlighted sources, read the sender’s decisions, and record a correction or RFI. **Download verified CSV** saves the current spreadsheet. **Download review packet** includes the original drawings and the continued history for the next recipient. The files stay out of the document library. The workstation accepts ZIPs up to 100 MiB, with a 25 MiB limit for each original DXF, review JSON, CSV and HTML table.

### Check every file in a quantity packet

To include the marked sheets, offline guide and other attachments in the integrity check, select **Include a file manifest for integrity checks** before downloading a DXF or PDF review. The CLI offers the same option on a ZIP export. Use fresh output paths.

```bash
cad-analyze review-takeoff bid-review.zip --packet bid-files.zip --with-manifest
cad-analyze review-takeoff bid-files.zip --require-manifest --csv-file received-bid.csv
cad-analyze review-pdf-change change.zip --output sheet-files.zip --with-manifest
cad-analyze review-pdf-change sheet-files.zip --require-manifest --output received-change.csv
```

The workstation and CLI check `manifest.json` whenever present, then replay the quantities against the originals. Version 1 inventories each payload by relative name, role, media type, byte length, SHA-256, producing software version and source members. Reordering the ZIP or changing its timestamps is fine. Editing a file, adding a member or repeating a name fails verification. The workstation limits each inventoried payload to 25 MiB.

Older deliveries still open without a manifest. When you expect one, use `--require-manifest` to catch removal. Select the export option again for each new delivery. An inventory can detect corruption. Anyone can rebuild it, so confirm the sender and the expected drawing hashes separately.

### Price reviewed DXF quantities

Use `cad-analyze price-takeoff` offline with a [reviewed quantity packet](#send-a-quantity-review-to-another-estimator)
or a review JSON and both original DXFs. The CLI remeasures the drawings before
creating a map, calculating an estimate or verifying a delivery.

1. Generate a blank map. For each row, replace `"code": null` with an item
   code from your book or keep it null. Leave the schedule hash, full row IDs,
   scopes and units intact. A change of drawings or measurement settings
   requires a fresh map.
2. Prepare a [version 1 price book](tests/fixtures/revision/pricing/office-book.json).
   Use one region and one three-letter currency with two decimal places for
   amounts. Enter each nonnegative unit rate as a decimal string with up to
   eight fractional digits. Give each quote a source, an effective date and
   an optional inclusive expiry date. One code can have multiple nonoverlapping
   periods for the same scope and unit.
3. Confirm the latest review action, date and rates. Save the JSON, then
   reproduce it with the same inputs. The examples below assume a ZIP with
   a file manifest. For a JSON review, replace `bid-files.zip --require-manifest`
   with `review.json --before issued.dxf --after addendum.dxf`.

```bash
cad-analyze price-takeoff bid-files.zip --require-manifest --template map.json
# Fill in the codes in map.json and supply your local book.json.
cad-analyze price-takeoff bid-files.zip --require-manifest --mapping map.json --book book.json --as-of 2026-06-30 --output estimate.json
cad-analyze price-takeoff bid-files.zip --require-manifest --mapping map.json --book book.json --as-of 2026-06-30 --verify estimate.json
```

A complete total requires every schedule row, including unchanged rows, to
have an accepted or corrected quantity and a current rate. A zero rate is
valid. Missing prices, open questions, pending decisions and coverage warnings
withhold the total. Inspect `status`, `coverage_warnings`, `lines` and
`priced_subtotal`. A successful verification can reproduce an incomplete
estimate. Read its status before using a figure.

Lengths use mm, cm, m, in, ft or yd. Areas take the corresponding `sq_`
prefix. Counts use `ea`. The calculation converts each side into the rate
unit, rounding converted quantities to 12 decimal places. It rounds the base
amount, waste allowance and markup separately to cents using decimal half-up.
Optional `--waste-percent 10 --markup-percent 15` adds 10% to each base amount
and then 15% to the base plus that allowance. Both default to zero. Repeat
the same options when verifying. The signed change subtracts the baseline
from the revised amount. This is a cost comparison. It does not determine
what to order.

The file includes both source references, the full review history, mapped
quotes and digests of the normalized book and map. Unselected quotes stay in
the local book. Share the original inputs only with authorized recipients.
Verify supplier identity separately.

#### Reproduce the fictional office estimate

Run from the checkout in a directory with fresh output filenames. The
four acceptances below are specific to the [office drawings](src/cad_dxf_agent/examples/office/README.md).
For a real job, review each row against both sources first.

```bash
office=src/cad_dxf_agent/examples/office
rates=tests/fixtures/revision/pricing
cad-analyze compare-takeoff "$office/issued.dxf" "$office/addendum.dxf" --unit ft --output measured.json
cad-analyze review-takeoff measured.json --row 9c3d1279d665 --accept --reviewer Example --save floor.json
cad-analyze review-takeoff floor.json --row 883d50af15e9 --accept --reviewer Example --save exterior.json
cad-analyze review-takeoff exterior.json --row 9581978c280f --accept --reviewer Example --save partitions.json
cad-analyze review-takeoff partitions.json --row f46d1776ccd4 --accept --reviewer Example --save office-review.json
cad-analyze price-takeoff office-review.json --before "$office/issued.dxf" --after "$office/addendum.dxf" \
  --mapping "$rates/office-map.json" --book "$rates/office-book.json" --as-of 2026-06-30 --output office-estimate.json
```

The 20 ft partition converts to 6.096 m at USD 52.50/m, adding USD 320.04.
One new outlet adds USD 40.00. The floor stays at USD 1,200.00 and the
existing perimeter is explicitly included at zero. Expect USD 1,280.00
before and USD 1,640.04 after, a USD 360.04 increase. Change the date to
2027-01-01 and use a new output path. The partition rate has expired, so
only the USD 40.00 change in the priced subtotal remains.

### Send an estimate for review

Install the spreadsheet and memo writers with `python -m pip install '.[office]'`.
For a ZIP with source highlights, use the [patched image dependency](#install-the-patched-image-dependency)
and the drawing extra. From the checkout, continue the fictional office example above.

```bash
python -m pip install -r web/backend/requirements-pillow.txt '.[office,draw]'
cad-analyze price-takeoff office-review.json --before "$office/issued.dxf" --after "$office/addendum.dxf" \
  --mapping "$rates/office-map.json" --book "$rates/office-book.json" --as-of 2026-06-30 \
  --verify office-estimate.json --packet bid.zip
```

For a single file, replace `--packet bid.zip` with `--workbook costs.xlsx` or
`--memo questions.docx`. Choose new output paths. Keep the canonical JSON for
quantities outside spreadsheet precision. The ZIP includes both original DXFs,
the reviewed estimate with its history and selected quotes, the two Office files,
a PDF, a guide and a manifest. Check permission to share these files and notes.
The full price book stays with the sender.

Send the printed ZIP SHA-256 through a separate trusted channel. As the recipient,
replace `DIGEST` below with that value. Keep the unopened original.

```bash
cad-analyze review-estimate bid.zip --sha256 DIGEST
cad-analyze review-estimate bid.zip --sha256 DIGEST --book book.json --mapping map.json --reissue checked.zip
```

The first command checks every member against the pinned delivery, remeasures
the drawings and recomputes the amounts from the included quotes. Only the
original book and map can independently confirm quote selection and unavailable
rates. Supply both for that check. A digest from the same untrusted source as
the ZIP cannot establish who sent it.

`--reissue` also regenerates the workbook, memo and PDF and requires matching
bytes before copying the original. Use the sender's software and renderer
versions. A difference in fonts or renderer versions can prevent reissue.
Each uncompressed member is limited to 256 MiB.

To audit the partition, open **Lines** in `estimate.xlsx`. Follow the source
link for PARTITIONS to the full row ID, handle 43 and pages 6–7 of
`changes.pdf`. Follow the quote and cost links to reconcile 6.096 m at USD
52.50/m to USD 320.04 before allowances. Check **Exclusions** for gaps.
Record responses in a copy of `memo.docx`. A reviewer must still update the
source review and reprice it for the answer to change the estimate.

### Run All Quality Checks

```bash
make check
```

This runs: lint → format check → type check → tests → smoke test.

### Individual Quality Commands

```bash
make lint        # ruff check
make format      # ruff format
make typecheck   # mypy
make test        # pytest
make smoke       # smoke test script
make security    # bandit + pip-audit
```

### Launch the desktop app

From the repository root with the virtual environment active:

```bash
python -m pip install ".[gui]"
cad-dxf-agent
```

To open a drawing directly, run `cad-dxf-agent "office plan.dxf"`. The editor shows the drawing name in its title after it loads. If you install the Windows desktop package with DXF file associations enabled, choose **Open with → CAD DXF Agent** in File Explorer. DWG opening requires an installed ODA File Converter.

On minimal Ubuntu systems, Qt needs the system graphics libraries `libegl1`, `libgl1`, `libxkbcommon0` and `libfontconfig1`. The X11 platform plugin also needs `libxcb-cursor0`.

Choose **Open File…**, enter an edit request, and click **Plan & Preview**. Select the operations you want and use **Apply Selected** to save an edited copy. For PNG export, PDF export or PDF input, [prepare the image build](#install-the-patched-image-dependency) and run `python -m pip install -r web/backend/requirements-pillow.txt ".[gui,draw,convert]"` followed by `python scripts/verify_pillow.py`. The desktop switches to the saved drawing after Apply. Undo and Redo switch the geometry used for statistics, subsequent plans and exports. Each published copy remains on disk. Choose a separate delivery filename. A failed save or conversion preserves the source and any previous export. The default planner uses mock responses. For model-backed editing, configure a provider as described below. [Bring your own LLM provider](#bring-your-own-llm-provider)

### Run the browser app locally

From the repository root, start the single-user workstation with Docker and the Compose plugin:

```bash
docker compose up --build
```

Open **http://localhost:3000**. The first launch downloads the images and dependencies. Docker serves the compiled browser and proxies drawing requests to the API on the same address. Its browser image contains Caddy and the compiled application assets. Firebase sign-in belongs to the separate shared-host build. You need no host Python or Node installation, Firebase account, or domain. The default planner can demonstrate edits without an API key. The browser loads its UI and drawing fonts from the workstation. With the default mock planner, opening the office example and generating its summary work with external network access blocked after setup. Open `http://localhost:3000/privacy` for details on temporary session files, the saved library and optional external services. Only the browser port is published, on your computer’s loopback interface. For model-backed edits, set the [planner settings](#plan-edits-with-a-local-model) under `services.api.environment` in a local `compose.override.yaml`. Use a model endpoint reachable from the API container.

If port 3000 is occupied, add `CAD_BROWSER_PORT=8300` to the project’s `.env` file and run `docker compose up -d`. Open `http://127.0.0.1:8300`. Run `docker compose port browser 3000` to see the published address.

To stop the workstation, press Ctrl+C or run `docker compose down`. The next `docker compose up` reopens the same local library. The named volume defaults to `cad-workstation_library`. When you reopen a saved DXF, the workstation can recreate the original PNG preview from the library drawing. After an approved edit, it can also recreate the edited preview from the saved revision.

If you already have drawings in the standalone Docker API volume, stop that API and add this to `compose.override.yaml` before starting the workstation:

```yaml
volumes:
  library:
    external: true
    name: cad-local-home
```

#### Use your workstation over SSH

For personal access from a laptop, start the workstation on a server where you have Docker and SSH access. Run `docker compose up -d --build --wait` in the checkout on that server. Its browser port stays on the server’s loopback interface. The server’s IP address is sufficient.

On your laptop, run the following command with your SSH username and the server’s IP address. Keep the terminal open while using the app.

```bash
ssh -NT -o ExitOnForwardFailure=yes -L 127.0.0.1:8300:127.0.0.1:3000 user@SERVER_IP
```

Open **http://127.0.0.1:8300** on the laptop. The first port in the command is the laptop port. The second is the server’s published browser port. The drawing library stays on the server, and browser downloads go to the laptop. Close the tunnel with Ctrl+C. Anyone with access to this workstation uses the same local library identity. [Shared hosting for separate accounts](#host-the-browser-app-for-a-team)

#### Review and save a drawing

To keep a DXF, click **Upload** in the **Documents** sidebar and select `tests/fixtures/revision/clean/master.dxf` or your own drawing. Open its library entry to edit it. After restarting the workstation with the same library, open the entry again to resume from the saved working DXF. The original stays in the library. Undo history starts fresh in the new session. Select **Info** to see the drawing units and layers, including empty layers defined in the DXF. Info updates after Apply, Undo and Redo to match the active revision. The main **Upload a drawing for this session** control opens a temporary session for DXF, PDF or DWG.

Select the proposed operations you want, then choose **Review Selected** to inspect their target handles, layouts and parameters. **Approve & Apply** saves that reviewed selection. **Reject** takes you back to the list. The browser validates that selection against the working DXF and your protected layers. If the connection drops after approval, choose **Retry apply** in the same session. It returns the saved result for that plan, including the source and downloaded DXF checksums, without moving the geometry twice. Starting another plan, changing the drawing, or ending the session clears that receipt. Download the edited copy after Apply succeeds. The DXF revision note records the movement distance and signed X/Y offsets. Model-space distances use the units declared by the drawing. Files without known units report drawing units, and paper-space moves report layout units. R12 files store the note as single-line TEXT entities. The next edit starts from that revision. Undo and Redo restore the drawing used for subsequent plans and downloads. If any selected edit or the save fails, the previous download remains available.

To review two saved drawings, open **Documents** (use **Info** if the sidebar is collapsed), choose **Compare from library**, and select the master and revision. The comparison uses the originally uploaded DXFs. Each change lists the affected layer and native handles. Download the JSON report for both source filenames and hashes, or the DXF overlay to inspect changes in your CAD editor. Closing the dialog returns you to your active drawing.

For a quantity handoff, select **Quantity schedule**, choose the measurement unit, and click **Measure quantities**. Expand a scope to see its DXF handles or expand a source filename to see excluded geometry. An unavailable measurement needs estimator review. Click **Pending** on a row to accept the measurement, correct both quantities, or raise an RFI. Enter the reviewer and, for a correction or RFI, a reason or question. Record minutes if you are timing the review. In the row editor, choose **Inspect source drawings** to see the contributing geometry in red on each original drawing. Switch between **Before** and **After**, or use **View actual size** to inspect the highlighted area. Each view lists its model-space coordinates and handles. The editor keeps your draft decision while you inspect the drawings. Click a reviewed row to inspect its decision history or reopen it.

Use **Scope or row ID** to find a row anywhere in the schedule. Enter part of a scope name, paste a full row ID from the CSV, or enter the ID prefix printed in the PDF index. Expand the scope to see its full ID and source handles. **Measurement status** limits the table to changes such as added or removed quantities. **Review status** locates pending rows, corrections or outstanding RFIs. A reopened row returns to Pending and keeps its decision history.

**Download verified CSV** reproduces the full schedule against both original drawings, including when filters show only one row. Download the review JSON or packet to retain the decision history. These controls also work when opening a received DXF review packet.

**Download review JSON** saves the recorded decisions. To resume, select the same issued and revised DXFs in their original order, measure in the saved unit, then choose **Open review JSON**. The workstation checks both files by content, so renamed library copies work. It reproduces the saved measurement version and join tolerance, including for reviews created with an earlier CLI. Check **Measurement version** above the table before continuing. Row inspection, new decisions and packet downloads use that version. Choose **Compare another pair** and measure again to see a fresh schedule under the current rules. **Download review packet** includes both original DXFs, the measured and reviewed spreadsheet, indexed PDF highlights, and the decision history. A recipient can open the ZIP from **Documents → Open DXF review packet** on their workstation or use the following command to verify the included DXFs and spreadsheet. Use `cad-analyze review-takeoff --help` to record approvals, corrections or RFIs.

```bash
cad-analyze review-takeoff quantity-review.zip
```

Click along a line, polyline, circle or arc in the DXF viewer to select its outline. Other entity types use their insertion point where available. Zoom in to narrow the selection radius. At a crossing, choose the intended handle from the list of layers and layouts. With a selection active, enter `Move selected by (10, 0)` to move those entities ten drawing units along X, or `Delete selected` to propose their removal. Check the source handles in the preview. Choose **Clear** beside the selection tags before requesting an edit elsewhere. To refine an alignment, open **Compare**, upload the revision, and choose **Refine**. Click corresponding points on **Original** and **Revision**, then choose **Re-align**. Each marker uses its source drawing’s native coordinates. Translation and RMS residual are reported in master drawing units. Each point can correspond to one point on the other drawing. Repeating an identical pair counts once. If the workstation reports conflicting pairs, choose **Undo last pair** to correct the picks and **Re-align** to retry. The previous comparison stays available after a rejected alignment.

For precise edits, use native DXF handles from the preview. For example, `change text of 2F to "delete entity 30" then move 2F by (3, -2)` puts the quoted words on the drawing and moves that label three units right and two down. Check both operations before approving. You can join move, text and delete commands with `then`. If a command is incomplete or a handle falls outside your selection, the workstation asks for clarification before offering any edits. The **Review Selected** screen rehearses the selected operations in order on an in-memory copy of the current DXF. When two edits target the same entity, the second row starts from the first row’s result. Changing the selection starts a fresh rehearsal. A blocked preview shows the reason and leaves the current drawing available.

After picking entities in the drawing, choose **Transform selection…** beside the selection tags. Edit the example values and choose **Send** to propose the transform. You can also type a native handle directly. These commands work when the model is unavailable. Offsets and pivot coordinates use the drawing units in the target layout. Review positions and arc endpoints use world coordinates in that layout. A raised point includes Z. Arc angles use the object plane indicated by the normal. Click a review row to center the viewer on its position. On reopening the drawing, click the visible stroke to select a mirrored arc, an inclined circle, a partial ellipse or a bulged polyline. The picker measures XY distance in the plan view. The browser can request a display copy for inclined curves; the download retains the original DXF geometry and elevation.

| Command | Effect |
| --- | --- |
| `copy selected by (12, -3)` | Keep each original and create a displaced copy in its layout. Later commands using the same handle still address the original. |
| `rotate 2F by 90 degrees about (10, 20)` | Turn the entity counterclockwise about that point. Use a negative angle or a positive angle followed by `clockwise` to turn the other way. |
| `scale selected by 1.5 about (10, 20)` | Multiply planar offsets from the pivot by 1.5. Elevation stays unchanged. |
| `mirror 2F across x=10` | Reflect the original across the vertical line at X = 10. Use `y=10` for a horizontal line. |

Join commands with `then` to review the sequence together. **Review Selected** shows the native result before approval.

If a library drawing fails to open, the error identifies an unreadable DXF or unavailable saved data. You can continue in the drawing already open. Retry once the library is available. For a damaged drawing, restore a backup in a separate volume and verify the working revision there.

#### Back up or restore the Docker library

Open **Documents** at least once to initialize the library. Take a backup while the workstation is running. This saves committed original drawings, working revisions and their edit history in one SQLite snapshot. Changes made after the snapshot stay in the live library. Allow temporary disk space in the API container for one copy of the database.

```bash
backup_dir=$(mktemp -d "$HOME/cad-library-backup.XXXXXX") &&
  docker compose exec -T api cad-analyze backup-library --output - > "$backup_dir/library.tgz.part" &&
  tar -tzf "$backup_dir/library.tgz.part" > /dev/null &&
  mv "$backup_dir/library.tgz.part" "$backup_dir/library.tgz" &&
  echo "$backup_dir/library.tgz"
```

To open that backup alongside the running workstation, use the same shell or set `backup_dir` to the saved directory. Choose an unused host port and a fresh Compose project name. The restore command below uses the base Compose file so a local volume override cannot redirect it into your existing library.

```bash
docker compose -f compose.yaml -p cad-restore run --rm --no-deps -T api sh -ec 'test ! -e /home/app/library && tar xzf - -C /home/app' < "$backup_dir/library.tgz" &&
  CAD_BROWSER_PORT=3001 docker compose -f compose.yaml -p cad-restore up -d --build --wait
```

Open `http://127.0.0.1:3001` to inspect the recovered drawings. The primary workstation continues serving its own library on its original port. This also restores archives made with the earlier stopped-workstation procedure. The restore command requires an empty destination library. To stop the recovery workstation and retain its volume, run `docker compose -f compose.yaml -p cad-restore down`.

#### Run the frontend and API from source

For development, use Python from the quickstart and Node.js 22 with npm. The following commands use a POSIX shell and two terminals.

In the first terminal, from the repository root with the virtual environment active:

```bash
python -m pip install -r web/backend/requirements-pillow.txt ".[draw,convert,web]"
CAD_LOCAL_LIBRARY_DIR="$HOME/.local/share/cad-dxf-agent" CAD_WEB_DEV_MODE=1 python -m uvicorn web.backend.main:app --host 127.0.0.1 --port 8322
```

In the second terminal, start from the repository root:

```bash
cd web/frontend
npm ci
VITE_DEV_AUTH=1 npm run dev
```

The local library uses SQLite and one local identity. Keep this mode on localhost. To save a live backup from the same Python environment, run `cad-analyze backup-library --library-dir "$HOME/.local/share/cad-dxf-agent" --output library.tgz`. Choose a new filename for each backup. To restore, extract your archive into a fresh private directory and start the API with `CAD_LOCAL_LIBRARY_DIR` pointing to the extracted `library` subdirectory. Omitting that variable gives you a temporary in-memory library.

To discard a library document’s saved edits through the workstation API, use `DELETE /api/documents/{doc_id}/work-progress`. A successful reset keeps the original DXF and clears the saved working revision and edit history. The next library open or reconnect starts from the original. A tab that already has the old edit can still download it until its temporary session expires. Further edits in that detached session are temporary. Open the document from the library to start saving edits to it again.

### Host the browser app for a team

The public demo was retired. To offer a shared URL, serve the Vite production build (`web/frontend/dist`, generated by `npm run build`) over HTTPS, serve the SPA entry point for browser routes, and route `/api/` requests to your FastAPI backend. A hosting provider’s HTTPS address works without a custom domain.

For authenticated use, leave both development flags unset. Configure your own Firebase Auth project, enable the sign-in methods your team uses, and authorize the frontend hostname. At frontend build time set `VITE_FIREBASE_API_KEY`, `VITE_FIREBASE_AUTH_DOMAIN`, `VITE_FIREBASE_APP_ID`, `VITE_FIREBASE_PROJECT_ID`, `VITE_FIREBASE_STORAGE_BUCKET`, and `VITE_FIREBASE_MESSAGING_SENDER_ID`. The backend uses Firebase Admin credentials for that project, Firestore for user records, and the Google Cloud Storage bucket selected by `CAD_DOCUMENT_BUCKET` for documents. If the API has a separate origin, configure `VITE_API_URL` for the frontend and `CAD_WEB_CORS_ORIGIN` for the backend. [Hosting retirement and retained auth code](https://github.com/jeremylongshore/cad-ai-agent/pull/190)

The hosted library saves edit history and the working DXF in one versioned GCS object. Each save replaces the GCS generation it read. If another save commits first, the stale write fails. The browser reports an unconfirmed save and keeps the active DXF available to download. Existing two-object saves reopen with the current backend. Upgrade all API instances before resuming edits, and use this version or newer to read newly saved revisions. The original uploaded DXF remains a separate object. Access-time updates and deletions also check the document metadata generation, so an older open cannot restore a deleted library entry once every API instance is upgraded. If deletion cannot be confirmed, refresh the library and retry if the entry is still present. During a listing outage the sidebar keeps its last successful list and offers **Retry**. Uploads that require the unavailable storage count return HTTP 503.

Build the hosted API with `docker build -t cad-review-api .`. The image includes DXF and PDF support. For DWG
conversion, place your licensed `oda.deb` in the repository root and build with
`docker build -f web/backend/Dockerfile -t cad-review-api-oda .`. With the converter supplied, the build runs as the API user to write an R2018 DWG and reopen it through the workstation importer. It checks drawing units, the native line handle, endpoints, and the layer lock. To repeat the check on the built image, run `docker run --rm cad-review-api-oda python scripts/verify_oda_install.py`.

To run browser checks against your deployment, set `E2E_BASE_URL` to its HTTPS origin
and supply `E2E_TEST_EMAIL` and `E2E_TEST_PASSWORD` for a dedicated test account.
In `web/frontend`, run `npm run e2e:prod -- e2e/auth-flow.spec.js`. The manual GitHub
canary uses the repository variable `E2E_BASE_URL` and the two test-account secrets.

## Testing Without an API Key (Mock Mode)

The default LLM provider is `mock`, which uses simple keyword matching to generate operations. This lets you test the entire pipeline offline:

```bash
# Set in .env or environment (this is the default):
export CAD_LLM_PROVIDER=mock

# Run the smoke test:
python scripts/smoke_test.py
```

The mock provider responds to keywords like "move", "delete", "text", "rename" in your prompt.

## Bring Your Own LLM Provider

### Plan edits with a local model

Start a model server that supports the Chat Completions API with JSON Schema output.
For example, with Ollama running locally, install the example model once and launch the desktop app
from an activated environment with the GUI extra installed.

```bash
ollama pull qwen2.5:3b
export CAD_LLM_PROVIDER=chat-completions
export CAD_LLM_BASE_URL=http://127.0.0.1:11434/v1
export CAD_LLM_MODEL=qwen2.5:3b
export CAD_PLANNER_TIMEOUT=600
cad-dxf-agent
```

Open a DXF with a text label, request a change such as “Rename the room label STORE to ARCHIVE,”
then review the target handle and proposed text before applying it to a copy. For a label edit the model must supply the original text on that handle. A mismatch stops the proposal. The same settings
work in the browser when you set them on the API server before starting it.
The adapter sends the request, conversation history and a structured drawing summary including
drawing units, entity handles, layers, positions and text to the configured endpoint. It connects directly to that endpoint and omits the local DXF path,
raw file and rendered image. With the desktop app or API backend and model server on the same machine, the loopback URL keeps
the exchange local. For a single named rename such as `Rename the room label STORE to ARCHIVE. Leave OFFICE as drawn.`, the workstation checks the proposed handle and replacement against the native text. If multiple labels read STORE, select one and repeat the request. A matching explicitly selected label can be renamed without calling the model. Use quotes around names with spaces.

**Docker Compose workstation.** Put the following in `.env` beside `compose.yaml` to use an existing Ollama container with the model installed:

```dotenv
CAD_LLM_PROVIDER=chat-completions
CAD_LLM_MODEL=qwen2.5:3b
CAD_LLM_BASE_URL=http://cad-model:11434/v1
CAD_PLANNER_TIMEOUT=600
```

Run `docker compose up -d --build --wait`. For a model container named `ollama`, run `docker network connect --alias cad-model cad-workstation_default ollama` once to give the API a private route to it. If you set a custom Compose project name, use its `<project>_default` network. The model must listen on its container network interface. To remove the workstation network later, first disconnect the model with `docker network disconnect cad-workstation_default ollama`. You can also supply the HTTPS URL of a reachable compatible endpoint and set `CAD_LLM_API_KEY` in the project `.env` when it requires authentication. Inside the API container, `127.0.0.1` refers to that container.

Open `http://localhost:3000`, upload a labeled DXF, request a rename, review the original text and handle, then approve and download the edited drawing. Model settings go to the API service only. After changing them, run `docker compose up -d --wait` again and reopen the drawing to begin a new session. With the model settings unset, the workstation uses its built-in offline planner.

For a different compatible server, set its API base including any path prefix (such as `/v1`).
The adapter appends `/chat/completions`. Use `CAD_LLM_API_KEY` if the server requires bearer
authentication. Use HTTPS for remote servers. `CAD_LLM_MAX_OUTPUT_TOKENS` limits each completion
(default 4096). Set `CAD_LLM_JOB_OUTPUT_TOKENS` on the desktop or API process to cap the combined output of a chat edit, including retries and corrections. For example, a 6000-token job with a 4096-token per-completion limit can request up to 4096 tokens initially. If the endpoint reports 3000 completion tokens used, the next request can ask for up to 3000. When usage is missing or the connection fails, the planner counts the full requested allowance. An unset job limit keeps the per-completion limit alone. Zero disables model completions while explicit handle edits still work. The endpoint must honor the requested maximum. Input tokens and provider pricing are separate.

The workstation shows provider-reported input and output tokens beneath each Chat Completions edit proposal. Counts include retries and validation corrections for that edit. If only some requests report a count, the display gives their subtotal and coverage. An unreported count stays unknown. The structured API returns these values in `audit.token_usage`, and the legacy plan endpoint returns `token_usage`. Local deterministic edits do not call the model. The output-token budget still uses its reservation when a provider omits usage.

To limit **one Chat Completions edit** in USD, configure the following settings
on the desktop or API. Compose forwards them to the API only. The example rates
are hypothetical. Use upper bounds for your endpoint and model.

```dotenv
CAD_LLM_JOB_MAX_USD=0.05
CAD_LLM_ENDPOINT_MAX_INPUT_TOKENS=8000
CAD_LLM_INPUT_USD_PER_MILLION=2
CAD_LLM_OUTPUT_USD_PER_MILLION=10
```

The endpoint must enforce the maximum billable input on every request, including
history, schema and corrections. It must honor `max_tokens` and report honest
counts. This adapter has no portable way to enforce the server's input limit.
Use this control only when the two rates cover all billable tokens and there
are no other fees. It applies per edit across retries, with a separate allowance
for each simultaneous edit. Other providers, separate edits and account-wide
spending are outside its scope.

At these rates, reserving 8,000 input tokens costs $0.016. The first request can
ask for up to 3,400 output tokens, subject to both token limits. Only valid
reported counts release the corresponding unused allowance. Unknown usage
keeps its full reservation. A count above a configured ceiling stops the edit
and requires checking the provider's billing. A breach can already have incurred
cost. No further request runs when the remaining allowance cannot cover the
input ceiling and one output token.

Use plain decimal USD amounts with up to six fractional digits and positive
rates. Set only `CAD_LLM_JOB_MAX_USD=0` to disable paid completions. Explicit
handle edits remain available. Leave all four settings unset to disable monetary
accounting. Incomplete or malformed settings stop startup. Chat receipts show
the upper bound and limit in USD as decimal strings in `cost_upper_bound_usd`
and `cost_limit_usd` alongside reported tokens. Reconcile actual charges with
the provider.

For an offline trial, [estimate the cost of an edit run](tests/fixtures/revision/README.md#estimate-the-cost-of-an-edit-run)
from individual attempts and a dated rate card. Replay failed requests,
cache discounts and validation corrections. Check whether the next edit
fits the remaining trial budget before sending any requests.

`CAD_PLANNER_TIMEOUT` gives the whole model planning job one time budget in seconds (default 60). Waiting for a provider slot, loading the configured provider, retry delays, and validation corrections all use that budget. An explicit handle-based command such as `move A1 by (10, 5)` uses the local planner when the drawing contains that handle, even if the configured model plugin is unavailable. If planning times out, your existing drawing stays available and you can submit another request. If the model plugin exits during an edit, the browser reports a provider error (HTTP 502). You can retry in the same session or move a known handle directly. On CPU-only machines,
a cold model may need a longer timeout. The browser waits for the API to finish planning. If you run a reverse proxy in front of the API, allow enough time for planning in its upstream read timeout. The desktop reports why an endpoint call failed.
[Ollama API compatibility](https://docs.ollama.com/api/openai-compatibility)

### Stop a pending edit

While the workstation is preparing a proposal, choose **Stop** beside the
prompt. Wait for **Planning stopped** before sending a replacement. Your prompt
stays visible in chat. The stopped request adds no proposal to the review
queue or model history. An edit you already applied stays in the drawing.
If the proposal finished first, inspect or discard it normally. If the
workstation cannot confirm the stop, retry it or wait for the response.

Stopping prevents further planner retries and corrections. A request already
sent to a provider may finish and incur charges. Its reply is discarded and
its provider slot stays occupied until the call returns. You can still use
a direct handle command while model slots are busy.

For an API client, send a fresh UUID in the optional `planning_id` field
of `POST /api/v2/prompt` or `POST /api/plan`. To withdraw that request, POST
the same `session_id` and `planning_id` to `/api/plan/cancel` using the same
identity. A confirmed stop returns `{"cancelled": true}`. The original request
returns HTTP 409 with `detail.code` set to `planning_cancelled`. A false result
means there was no matching pending edit. An active duplicate ID returns
409 on submission. Use a new ID for every retry. Cancellation applies only
to planning. Review and Apply use the separate `plan_id`.

### Optional Gemini HTTP proxy

External clients that use `POST /v1/generate` can run the standalone service in
`proxy/`. The desktop editor and browser workstation use the provider settings
above. To run the proxy, install `proxy/requirements.txt` in a separate Python
environment. Configure Application Default Credentials with access to Vertex AI,
set `CAD_GCP_PROJECT`, `CAD_GEMINI_MODEL` to an available model in your region,
and `CAD_ALLOWED_LICENSE_KEYS` to the comma-separated client keys.
`CAD_GCP_LOCATION` defaults to `us-central1`.

From the repository root, start the service and check its health:

```bash
python -m uvicorn main:app --app-dir proxy --host 127.0.0.1 --port 8080
```

In another terminal, set `CAD_LICENSE_KEY` to one of the allowed keys and run:

```bash
curl --fail http://127.0.0.1:8080/health
curl --fail http://127.0.0.1:8080/v1/generate \
  -H "Authorization: Bearer ${CAD_LICENSE_KEY}" -H 'Content-Type: application/json' \
  -d '{"contents":[{"role":"user","parts":["Describe the purpose of a DXF layer."]}]}'
```

The server sends the supplied message contents to Vertex AI. Results appear in
`candidates[].content.parts` as text or function calls for the client to handle.
For a follow-up tool result, append the returned model content unchanged before
the function response. This preserves call IDs and opaque model signatures.
Each proxy process allows 30 requests per minute per key by default. Set
`CAD_RATE_LIMIT_RPM` to change that limit.

To test without cloud credentials, use a fresh virtual environment and run the
following from the repository root. The contract tests start the proxy and a
loopback Vertex fixture. The test client is installed separately from the
production image.

```bash
python -m pip install -r proxy/requirements-test.txt
python -m unittest discover -v -s proxy -p test_contract.py
```

### Write a custom provider

For a different protocol, supply a Python provider that returns a structured `ChangeSet`.
Custom providers can use the same model, base URL and key settings.

#### 1. Implement the provider interface

Subclass `PlannerProvider` (`src/cad_dxf_agent/llm/providers.py`):

```python
# my_providers.py
from cad_dxf_agent.llm.providers import PlannerProvider
from cad_dxf_agent.models.ops_schema import ChangeSet


class MyProvider(PlannerProvider):
    @property
    def name(self) -> str:
        return "my-provider"

    def plan(
        self,
        prompt: str,
        drawing_context: dict,
        conversation_history: list[dict] | None = None,
    ) -> ChangeSet:
        # Call your model and return a validated ChangeSet of structured
        # operations. The engine validates and applies them — the model never
        # touches DXF. Read your own keys / endpoint / model from the
        # environment in __init__.
        ...
```

The contract is small (`plan()` + a `name`) and the provider must be constructible with no arguments.

#### 2. Point the app at it

`CAD_LLM_PROVIDER` accepts a dotted import path — `package.module:ClassName`:

```bash
export CAD_LLM_PROVIDER=my_providers:MyProvider
python -m cad_dxf_agent.app
```

The class is imported and validated as a `PlannerProvider` at startup. A bad path, or a class that isn't a `PlannerProvider`, **fails loudly** — it never silently degrades to mock and produces keyword-matched nonsense.

> The `src/cad_dxf_agent/llm/` package contains existing provider implementations you can copy as a starting point.

The built-in chat adapter produces text-based edit proposals. A custom provider can implement a tool loop using the drawing query and edit tools.

## AI Revision Notes

When enabled (default), the tool inserts a revision note on the `AI_REV_NOTES` layer after applying edits. Notes are generated deterministically from the operations — never from freeform LLM output.

Examples:
- `REV 8 - Column shift`
- `REV 8 - Moved entity east 2'-0"`
- `REV 5 - Updated text to 'New Label'; Deleted entity`

Configure via environment variables:
```bash
CAD_REVISION_NOTES_ENABLED=true   # true/false
CAD_REVISION_NOTES_LAYER=AI_REV_NOTES
```

Protected layers (TITLE, TITLEBLOCK, SEAL, REVISION) are **never** modified. AI notes and the sheet's revision history are separate.

## Preview a title-block revision

In the browser, open a DXF and choose **Info → Revision table**. On the desktop, use
**Revision table** on the toolbar. Both start with the current working drawing.
Select the exact sheet and block instance.
Check the suggested numbered tags against **Available cells**. For a text grid, select
**Sheet text**. When the tool detects one complete ruled schedule on the sheet, it fills in
the handles from top to bottom. Check the previous revisions and the empty slots. If there
are multiple grids, enter the TEXT and MTEXT handles for the one you intend to issue.
Include every history row and each blank row in issue order. Each row needs four existing cells for revision, issue date, description
and initials. A ruled space with no text entities cannot be mapped.

Enter the proposed issue details and choose **Preview row**. Check the first blank row,
native handles and earlier entries. In the browser, **Save preview** exports JSON for this drawing.
**Save template** exports a field mapping that you can load on another instance.
The preview leaves the DXF unchanged. You can [issue a copy](#issue-an-approved-title-block-row)
for the qualified ISSUE_BOX and ruled text grid templates. For other templates, keep the
browser preview and enter the revision in CAD. For ACAD_TABLE, [inspect the embedded values](#compare-native-table-cells) or [plan and check a row](#check-a-native-revision-row-returned-from-cad).

Try the two sheets in this checkout with the installed CLI. Use a fresh output directory.

```bash
sheet=tests/fixtures/revision/title_blocks/sheets.dxf
cad-analyze revision-table "$sheet"
cad-analyze revision-table "$sheet" --layout A-101 --target 4D \
  --row REV_1 DATE_1 DESC_1 BY_1 --row REV_2 DATE_2 DESC_2 BY_2 \
  --row REV_3 DATE_3 DESC_3 BY_3 --entry C 2026-12-25 "Coordination update" JD \
  --save-template issue-box.json --output first.json
cad-analyze revision-table "$sheet" --layout A-102 --target 5C \
  --template issue-box.json --entry C 2026-12-25 "Coordination update" JD --output second.json
cad-analyze revision-table "$sheet" --verify second.json
cad-analyze revision-table "$sheet" --layout Grid --target text \
  --row 7C 7D 7E 7F --row 80 81 82 83 --entry B 2026-12-25 "Coordination update" JD --output grid.json
```

A-101 proposes row 2. A-102 already contains B and proposes row 3. Grid proposes row 2.
Block templates check the units, block name, attribute definitions and instance field schema.
Text templates check units, layout, handles, type, style, layer and placement. Review the
meaning and order of manually mapped cells each time. The tool cannot infer omitted loose text.
Use `--verify` with the original bytes of the reviewed DXF, including any working edits.
It recomputes the supplied proposal and checks the saved result. It cannot establish authorship or approval.

Full tables, gaps, partial rows, duplicate revisions, ambiguous fields, locked or protected
layers and external blocks block the proposal. Native ACAD_TABLE records are read-only.
The CLI exits 0 for an inventory or usable preview, 1 for a blocked proposal and 2 for
invalid input or a failed replay. Add `--json` to print the complete report.

### Compare native table cells

Open **Revision table** and select the native table by layout and handle. The desktop
and browser show the embedded values in row order. In the browser, choose **Save table
snapshot** on the earlier drawing. Open the revised drawing, select the same table and
use **Compare earlier snapshot** to load that JSON. Choose **Save cell comparison**.
Verify the comparison against both original DXFs before relying on the earlier values.
Someone could have changed the uploaded snapshot.

Try the [sample pair](tests/fixtures/revision/title_blocks) from the repository root.
The first two commands create the reports. You can also run the last two commands
on the browser downloads.

```bash
samples=tests/fixtures/revision/title_blocks
cad-analyze revision-table "$samples/native-issued.dxf" --native --layout A-301 --target 34 --output native-table.json
cad-analyze revision-table "$samples/native-revised.dxf" --native --layout A-301 --target 34 --original "$samples/native-issued.dxf" --output native-comparison.json
cad-analyze revision-table "$samples/native-issued.dxf" --verify native-table.json
cad-analyze revision-table "$samples/native-revised.dxf" --original "$samples/native-issued.dxf" --verify native-comparison.json
```

**Check the graphics before relying on the history.** A DXF can store different text in
the cell, the drawing block and a cached display called a proxy. The current drawing
report gives the table layer and its lock state. For each supported representation,
it compares the stored text at each cell position with the embedded value. A difference
identifies the row, column, expected value and observed text. Block labels include
their MTEXT handles. Cached labels include their byte offsets in the proxy.

On A-301, look for locked layer `Revisions` and 17 cells checked in the block.
Changing just MTEXT handle `3C` to “Withdrawn” leaves the cell history unchanged,
but the graphics check identifies R3C3. Resolve differences in the authoring CAD
application before issuing a revision. A matching text anchor cannot establish font
appearance, clipping, viewport visibility, plotted output or linked data freshness.
For a table turned on the sheet, check **Table rotation** on each drawing. Version 5
reports the counterclockwise angle in degrees when the table direction and block
rotation agree in the drawing’s XY plane. The cell addresses stay local to the table.
For example, the third column remains C3 after a 90° turn. A cached label must use
the same rotation and insertion point. A conflicting angle, tilted plane, nested
transform or incomplete record can leave a check unavailable. Review warnings
even when the difference count is zero.

**Check plot visibility** in a version 6 report. A matching label can disappear
from a print. For example, putting MTEXT handle `3C` on a nonprinting layer
leaves all 17 cell checks intact but can remove “Issued for review” from A-301.
The report names the first exclusion it finds on the table or its block lines
and labels. Desktop and browser DWG export stop if either the source or the
reopened drawing has this problem. Check the layer in CAD, correct the drawing
and run a fresh review. Replaying versions 1–5 keeps the original checks.
Always inspect the actual plot before distribution.

**Check the second copy of the table.** The visible labels can match the embedded
cells even when another grid inside the DXF contains an old revision. Since version 4,
**Linked content** identifies the local TABLECONTENT object and compares its
supported stored strings, display text and empty positions with the embedded cells.
A difference names the cell and identifies which copy differs. Open the same
address in the authoring CAD application before issuing the sheet.

Try A-301, table 34, in the [linked example](tests/fixtures/revision/title_blocks/native-linked.dxf).

```bash
samples=tests/fixtures/revision/title_blocks
cad-analyze revision-table "$samples/native-linked.dxf" --native --layout A-301 --target 34 --output linked.json
cad-analyze revision-table "$samples/native-linked.dxf" --verify linked.json
```

The block matches at all 17 checked positions. Linked content 4F has three
differences. R3C3 stores “Withdrawn”, R4C3 displays “Prior route”, and R5C1
contains “C” where the embedded grid has a blank. A warning or unchecked grid
requires review. The check stays inside the DXF. It cannot confirm the state of
an external spreadsheet, field, style, geometry cache or plot.

**Distinguish formatting from changed wording.** Since version 3, a cell can show its
stored value, displayed text, format code and empty flag. Open
`tests/fixtures/revision/title_blocks/native-format.dxf` and choose A-301, table 34.
Or run this command from the repository root.

```bash
cad-analyze revision-table tests/fixtures/revision/title_blocks/native-format.dxf --native --layout A-301 --target 34 --output formatted.json
```

| Cell | What the reviewer sees |
| --- | --- |
| R3C3 | The stored “Issued for review” appears as “ISSUED FOR REVIEW”. The supported `%tc1` uppercase format explains the difference. The graphics check uses the displayed text. |
| R4C3 | The same format cannot turn “Pipe clearance” into “WITHDRAWN”. Review the conflict in CAD. |
| R5C1 and R5C2 | The first contains a numeric zero. The second is an empty numeric cell. |
| R5C3 and R5C4 | The unknown format and field remain unevaluated. |

Only the tested uppercase format on printable ASCII text is recognized. Formatted
cells stay read-only and appear under **review** in comparisons. The JSON records
numeric payloads as strings and binary data as hexadecimal. The type and units
are the drawing’s own codes. A cached numeric display does not establish a quantity.

The CLI can still verify archived reports against their original drawings.
Loading a version 1 snapshot compares embedded values only. Version 2 adds graphics
checks and preserves the earlier handling of format differences. Version 3 checks
typed values. Version 4 also recognizes the supported uppercase display when
a DWG round trip resets the value flags to zero. For rotation checks on both drawings,
save a new snapshot from the earlier DXF and compare it with the later sheet.

Rows and columns start at 1. In the issued and revised pair above, R3C3 changes from “Issued for review” to “Issued for bid”,
R4C4 loses its initials and row 5 gains four values. Three merged positions need
manual review. The comparison matches by address and requires the same layout, handle
and table size. Check row reordering yourself. Each table can have up to 4,096 cells,
524,288 characters total and 65,536 characters per cell.

Fields, block references, merged positions, conflicting values, display-only values
and unknown records need review even if their stored labels match. Check linked data
and displayed graphics in CAD. The reader never runs formulas, refreshes links or
writes to the table. Verification checks the saved report against the source files.
It does not certify the drawing or approve a revision.

### Check a native revision row returned from CAD

Plan four cells in the desktop app, browser or CLI. A drafter fills the native `ACAD_TABLE`
in a separate copy in CAD. Check that copy against the plan. Both DXFs stay
unchanged during review. The [sample files](tests/fixtures/revision/title_blocks)
are generated controls.

#### In the workstation

1. Open `native-before.dxf`, then **Info → Revision table**. Select **A-301 · Native table · 34**
   and expand **Plan or check a revision row**. For an applied comparison, choose the
   published run first if that is the drawing the drafter received.
2. Enter revision `C`, issue date `2026-12-26`, description `Valve relocated` and
   initials `TH`. Choose **Plan next row**. Check the history and the column order
   below. Choose **Save row plan** and record its SHA-256 separately with your review.
3. To resume later, open the same original drawing and table, choose **Reopen a saved
   row plan**, and enter the recorded SHA-256. Keep the saved JSON unchanged, including
   line endings. The workstation also accepts plans made by the CLI.
4. For **Returned DXF**, select `native-return.dxf`. Confirm the four values and positions,
   then choose **Check returned row** and **Save row check**. The returned drawing
   stays out of the library. To replay, select the same return and the saved check,
   then choose **Verify saved check**.

#### In the desktop app

1. Open `native-before.dxf`. On the toolbar, choose **Revision table**, select
   **A-301 · native · 34**, then choose **Plan or check a revision row**. The desktop
   reads the active drawing, including any edits already applied.
2. Check the original rows, enter the four values above and choose **Plan next row**.
   Select a cell to copy its planned value. **Save row plan** writes a new JSON file.
   Record the displayed SHA-256 with the approval.
3. To use a saved plan from any of the three tools, open the same original and table,
   choose **Reopen saved plan** and paste the recorded SHA-256. Confirm the values
   and positions. Choose **Check returned DXF** and pick `native-return.dxf`.
4. Compare the **Planned** and **Returned** columns. **Save row check** creates a
   receipt with both drawing hashes. **Verify saved check** replays an existing
   receipt against the same pair. Both actions reread the drawings. Choose a new
   filename when saving, as the desktop preserves existing files.

The desktop also respects protected layers and blocks in its active rules.
Locked and nonprinting tables remain available for inspection.

#### With the installed CLI

**1. Plan the row on the original DXF.** From the repository root, use a fresh
output filename. Supply the revision, date, description and initials in that order.

```bash
samples=tests/fixtures/revision/title_blocks
before="$samples/native-before.dxf"
cad-analyze revision-table "$before" --native --layout A-301 --target 34 \
  --entry C 2026-12-26 "Valve relocated" TH --output plan.json
cad-analyze revision-table "$before" --verify plan.json
```

Check the original history and these four addresses. The sheet puts initials
before the date. Row 6 must stay blank.

| Address | Printed header | Intended value |
| --- | --- | --- |
| R5C1 | REV | C |
| R5C2 | BY | TH |
| R5C3 | DATE | 2026-12-26 |
| R5C4 | DESCRIPTION | Valve relocated |

Record the displayed **Plan SHA-256** with the approval. Give the drafter the
reviewed instructions and keep the original DXF. The digest identifies the exact
plan bytes. It cannot establish who approved them.

**2. Check the returned copy.** For the example, use the supplied return below.
Replace the placeholder with the digest recorded during review. Use that same
digest when replaying the saved result.

```bash
returned="$samples/native-return.dxf"
approved="<reviewed plan SHA-256>"
cad-analyze revision-table "$returned" --original "$before" \
  --check-row plan.json --approve "$approved" --output checked.json
cad-analyze revision-table "$returned" --original "$before" \
  --check-row plan.json --approve "$approved" --verify checked.json
```

A successful check finds exactly the four planned values on the same layout
and table handle. It checks the remaining cells, table position, grid lines,
existing label anchors and supported style records. Block labels and any supported
cached and linked values must agree.

In the returned row, match each label to the cell directly above it. Keep its
horizontal position and its relative height within the row. Preserve the text
height, wrapping width, alignment, direction, layer, color, transparency and
style. For example, if the check flags R5C4, compare its description with R4C4
in CAD. For a first issue, the header is the only reference. A different
header design may require manual review.

Keep both DXFs, both JSON files and the approval record. Check the actual plot
for clipping, font substitution and readability, and inspect the rest of the
drawing separately. A saved check is subject to these placement and formatting
checks when replayed.

This check supports standalone, unlocked four-column tables with plain typed
text, an optional merged title, a header and complete history above the first
empty row. Recognized headers are REV or REVISION, DATE, DESC or DESCRIPTION,
and BY or INITIALS. Reordered columns are allowed. Partial rows, fields, shared
graphics blocks, unsupported overrides, nonprinting layers and unverified copies
stop the check. CAD saves that rewrite unsupported records may require manual
comparison. Native row plans cannot be used with `issue-revision`.

### Issue an approved title-block row

#### Browser and desktop

For a browser comparison, **Drawing to issue** lets you select the current working copy or
the output of a specific applied run. Check its run ID and expand **Revision operations**.
A **Partial drawing** contains the successful operations only. Resolve any outstanding
failures separately. A fully failed run has no drawing to issue. Opening a standalone DXF
on the desktop gives you just the contents of that file. Keep its comparison bundle for
the original decisions and failed operations.

Check the preview, enter your name in **Reviewer name**, then choose **Approve and issue copy**
in the browser or **Approve and issue ZIP…** on the desktop. Check the four reported handles
and values. The editor stays on your working drawing. In the browser, save **Download issue ZIP**
before leaving the session. **Download issued DXF** provides just the drawing. Open that
copy to continue editing it or to issue a later row.

The ZIP contains the exact input `source.dxf` and the `issue/` directory with the issued
drawing, approved preview and receipt. A browser comparison output also includes
`revision-run.json` with the run ID, bundle hash, outcome and operation results.
Keep the ZIP private if the source drawing is sensitive. Extract it into a new directory
and run this command from that directory to verify the row against the included input.

```bash
cad-analyze issue-revision source.dxf --verify issue
```

#### Issue a referenced sheet

When a host uses external DXFs, keep the reference files with the drawing. In the
browser, [save the complete set](#save-and-reissue-a-drawing-set) in Documents,
open it and apply any host edits. Inspect the updated dimensions. Review the row
and check the drawing and placement counts before approving. Save the full issue
ZIP for verification. Send `issued-set.zip` to someone who needs to open the
stamped host with its dependencies.

On desktop, open the host and use **Choose verified ZIP…** in the revision table
dialog. For the CLI, add `--drawing-set reviewed.zip` to the row preview, preview
verification and issue commands below. Use the portable ZIP from `xrefs --package`
with the exact working host. After editing the host, package the updated drawing
with its dependencies and review the row again. A bare host with unresolved links,
missing files or circular attachments cannot be issued. Direct overlays travel
with the set. Nested overlays stay excluded.

Extract the **full issue ZIP** into a fresh folder. It includes the pre-stamp
`source-set.zip` and the new `issue/issued-set.zip`. Verify both from that folder.

```bash
cad-analyze issue-revision source.dxf --drawing-set source-set.zip --verify issue
cad-analyze xrefs --archive issue/issued-set.zip --geometry
```

[Try the referenced sheet example](tests/fixtures/revision/README.md#issue-a-referenced-sheet)

#### CLI approval

Use the original DXF and either a workstation preview or `second.json` from the example
above. Run the first command, check the sheet, existing entries, destination and all four
proposed values, then copy the printed preview SHA-256 into the approval command.
Use your own reviewer name. In this example A-102 gets revision C in row 3.

```bash
cad-analyze revision-table "$sheet" --verify second.json
cad-analyze issue-revision "$sheet" --preview second.json \
  --approve "<reviewed preview SHA-256>" --reviewer "JD" --output issue-C
cad-analyze issue-revision "$sheet" --verify issue-C
```

Open `issue-C/issued.dxf` and check the sheet before distribution. The new directory includes
the exact `preview.json` and a `receipt.json` with the reviewer, sheet, target, row, old and
new values, native handles, dimension count and hashes. The original stays intact.
The writer reopens the staged copy before publishing all three files together. An exact
retry verifies the existing delivery. A mismatch stops without replacing it. Verification
reproduces the approved result from the original and the supplied records. The reviewer name
is self-reported. Keep an independently trusted approval record if you need proof of identity.

The three-row ISSUE_BOX uses millimetres. See the example in
`tests/fixtures/revision/title_blocks/sheets.dxf`. It needs an ordinary unscaled, unrotated
paper-space INSERT in an R2007 or newer text DXF, the original field positions and Standard
text style, and four empty attributes on the destination row. Map rows 1 through 3 in order.

If a layer warning appears, locate the reported handle in CAD. Check the block
reference, its attribute definitions and the fields on that sheet, including
earlier rows. Use visible, thawed layers with plotting enabled. Keep revision
fields off Defpoints. Correct the source and make a fresh preview before approving.
A saved preview that no longer passes these checks cannot be reissued.

For the **Grid** example, review `grid.json` and check revision A in row 1 and the four
empty handles 80, 81, 82 and 83 in row 2. Approve that preview's own hash.

```bash
cad-analyze revision-table "$sheet" --verify grid.json
cad-analyze issue-revision "$sheet" --preview grid.json \
  --approve "<reviewed grid SHA-256>" --reviewer "JD" --output grid-B
cad-analyze issue-revision "$sheet" --verify grid-B
```

#### Fill an empty revision frame

Some sheets have revision lines and headings but no text in the empty rows.
In **Revision table**, select the sheet and **Revision frame** by its outline handle.
Review the first empty row and the four insertion points. Approval adds four TEXT
entities to a new DXF. The receipt lists their new handles. Open the issued DXF
to continue with the next row.

Try the [sample frame](tests/fixtures/revision/title_blocks/frame.dxf) from the checkout.
The model has three empty rows. For the two-row paper layout, use
`--layout "Issue sheet" --target 43` instead.

```bash
sheet=tests/fixtures/revision/title_blocks/frame.dxf
cad-analyze revision-table "$sheet" --layout Model --target 34 --detect-grid \
  --entry A 2026-12-26 "Issued for review" JS --output frame-preview.json
cad-analyze revision-table "$sheet" --verify frame-preview.json
```

Check the row and positions, then use the preview's printed SHA-256.

```bash
cad-analyze issue-revision "$sheet" --preview frame-preview.json \
  --approve "<reviewed preview SHA-256>" --reviewer "JS" --output frame-A
cad-analyze issue-revision "$sheet" --verify frame-A
```

Recognition requires a millimetre R2007 or newer text DXF with a rectangular,
closed four-vertex LWPOLYLINE in the layout at zero elevation. Three full-height
LINE dividers and full-width LINE rules form a header and 1–100 equal rows
8–12 mm high. Columns must be at least 21, 33, 75 and 21 mm wide respectively.
Use REV, DATE, DESCRIPTION and BY in 2 mm middle-left TEXT, inset 1.5 mm
from each left edge, with the same upright Arial or txt style throughout.
Use plain ASCII with up to 6 characters for revision and initials, 24 for the
description and an ISO date. Rows fill from the top. Gaps, partial rows, locked
layers and ambiguous geometry prevent issuance. Embedded ACAD_TABLE objects
remain read-only.

#### Detect a longer revision schedule

Try the five-row **Register** sheet. The previous issues are A, B and C. Check that the
proposal selects row 4 with handles A1, A0, 9F and 9E. Row 5 should remain blank.

```bash
sheet=tests/fixtures/revision/title_blocks/register.dxf
cad-analyze revision-table "$sheet" --layout Register --target text --detect-grid \
  --entry D 2026-12-25 "Coordination update" JD --output register.json
cad-analyze revision-table "$sheet" --verify register.json
```

After checking the preview, supply the printed SHA-256 in the approval command.

```bash
cad-analyze issue-revision "$sheet" --preview register.json \
  --approve "<reviewed register SHA-256>" --reviewer "JD" --output register-D
cad-analyze issue-revision "$sheet" --verify register-D
```

The tool checks the entire rectangle again before issuing. For a sheet with multiple grids,
use repeated `--row` arguments for one complete schedule. A missing or overlapping rule
blocks issuance even with a manual mapping.

- Use an R2007 or newer millimetre text DXF and a paper layout at zero elevation.
- Draw five full-height vertical LINEs and one full-width horizontal LINE at each boundary.
  Allow one header and 1–100 data rows, each 10 mm high.
- Use REV, DATE, DESC and BY columns at least 22, 33, 95 and 20 mm wide respectively.
  Place each insertion point 2 mm from its left boundary at the row midpoint.
- Use 2 mm Standard text in all cells, including empty ones. Use plain MTEXT for the
  description column including its header, and TEXT for the other columns.

The writer stops on ambiguous overlaps and on sheet entities it cannot
safely rule out, including block references. The receipt records `target` as `text`,
`block` as `null` and each column name alongside the original entity handle.

For both templates, revision and initials each allow six characters, the date uses YYYY-MM-DD and the
description allows 28 characters. Use plain ASCII without DXF formatting, field or caret codes.
These are conservative field limits. Inspect the lettering with the fonts on the receiving system.

The CLI refuses stale input, protected or locked layers, unqualified templates and unsupported
text. Keep the preview as a sidecar in those cases. Issuing this row leaves any existing
AI notes alone. It never creates a note, unlocks a layer or changes a shared definition.

## Revision Workflow

Compare two DXF versions, review structural changes, and apply approved edits to produce a new drawing.

### CLI

```bash
cad-revision <command> [options]
```

| Command | What it does |
|---------|-------------|
| `cad-revision diff` | Compare two DXFs and output a changelog |
| `cad-revision align` | Check/preview alignment transform only |
| `cad-revision dry-run` | Preview proposed edits and optionally export an overlay |
| `cad-revision apply` | Apply approved changes to a new DXF |
| `cad-revision bundle` | Write a directory containing the DXF, overlay, changelog and application results |
| `cad-revision explain` | Human-readable explanation of changes |

Quick example:

```bash
# Compare and generate changelog
cad-revision diff master.dxf revision.dxf --output-dir ./out

# Full bundle with all changes auto-approved
cad-revision bundle master.dxf revision.dxf --output-dir ./bundle --approve-all
```

**Global flags:** `--json`, `--verbose`, `--version`

Revision matches below the default 60% confidence threshold need closer review. In the browser, choose **Approve eligible changes**, then refine the alignment or reject each low-confidence match. In the CLI, `--approve-all` cannot override this threshold. If a bulk request includes such a match, `apply` preserves the existing output and `bundle` records the failed operation alongside any successful changes.

**Exit codes** are 0 for no changes, 1 for changes found or successfully applied, and 2 for an error. If an approved edit fails, `apply` returns 2 and preserves the output path. A failed `bundle` also returns 2 and records each operation in `apply_result.json`. If either source DXF changes after comparison, run the comparison again and review its changes before applying. A stale export preserves the previous output, including the last downloadable revision ZIP. If an attribute or geometry update fails partway, its target keeps the state it had before that operation. Earlier successful operations on the same entity are retained. When only some edits succeeded, `run_metadata.json` identifies a `master.partial.<run_id>.dxf` for inspection.

When you approve an added block, the drawing reuses an equivalent master definition or imports the revision’s definition and nested blocks. If the name already belongs to different geometry, the review identifies the conflict and the added instance gets a separate definition. When the underlying geometry of an existing same-name symbol changes, the review also lists each affected instance by handle. Approve the instances that should use the revised definition. The others keep their original geometry. The modified overlay shows both shapes. A changed native block array has a separate review operation showing the old and new row and column counts, spacing in master units, and resulting placements. If the array also moved, you can approve that move independently. Across drawing units, complex definitions whose physical equivalence cannot be established are offered for review. Placement, orientation, signed scale, arrays and attached labels travel with the instance. Bind external references in the revision before comparison. When an import is needed, save the master in the revision’s DXF version or newer. Multiline instance labels require an R2018 or newer master. Older saved operations that contain only a block name use the named master definition.

Compare shows TEXT height and MTEXT base character height in the master drawing’s units. You can approve a height change separately from wording, rotation or placement. A height approval edits the entity’s own value. The shared text-style definition and MTEXT inline formatting keep their own settings. Relative inline heights follow the base height. Absolute inline heights retain their specified size. The bundle’s `run_metadata.json` records the expected and reopened native value for each approved height edit. A failed check withholds the drawing and returns a diagnostic receipt.

Compare lists a TEXT width factor as a multiplier. FIT and ALIGNED text keep their two native placement points. MTEXT wrapping width is a length in the master drawing’s units. Zero means no wrapping width is specified. For column notes the review shows changes to column width, gutter and total width. Approve width separately from wording, base height or a move. Incompatible column layouts produce a failed operation. The bundle’s `text_width_verification` records the expected and reopened dimensions on the original handle.

Compare also shows edits to formatted MTEXT runs, including changes to a single word’s height or color when the wording is identical. The review shows the affected column and an excerpt of the old and new DXF formatting. Approve that edit separately from moving or resizing the whole note. When a review writes MTEXT content, the bundle’s `mtext_content_verification` records the expected and reopened native contents on the original handle.

Compare lists graphic changes such as a new dash pattern, a lineweight change or removal of a true-color override. An approved edit keeps BYLAYER and BYBLOCK inheritance. Approve appearance separately from a move, or approve a new entity with its appearance. Delivery reuses matching layer and linetype definitions and can install missing layers and simple dash patterns. If a required definition conflicts with the issued drawing, the operation receipt names the conflict. Resolve the named resource in the source drawings and compare again. Complex linetypes require an equivalent definition in the master.

For R2000 and newer master drawings, Compare also delivers native ellipses. A reviewer can approve a changed center separately from changes to the axes, axis ratio and swept interval. The downloaded DXF keeps partial ellipses in their reviewed plane.

Approved circular arcs retain their center, radius, start and end bearings, drawing plane and signed thickness in the master drawing’s units. When an arc changes plane, its bearings travel with that plane in the same review operation.

Added TEXT and MTEXT labels carry their placement, height, orientation and text style into the master. MTEXT also retains inline formatting and column layout. If the master already uses the same style name with different settings, the added labels use a separate style. For an R2018 multi-column label with embedded content, use an R2018 or newer master to preserve the column layout.

### Verify a revision bundle

Extract the ZIP and open `run_metadata.json`. The `output_drawing.filename` field names the DXF for that run, including a partial delivery. Compute its SHA-256 with `sha256sum <filename>` on Linux or `Get-FileHash <filename> -Algorithm SHA256` in PowerShell and compare the result to `output_drawing.sha256`. A run in which every attempted edit failed has a null output field.

To trace a change, find the source handle in `review.operations`. Use its `op_id` to find the decision in `review.approval_set.decisions` and its application result in `apply_result.json`. New decisions record their status, reason and decision time. Rejected and pending changes have no application attempt. For an addition, the operation identifies the revision source handle and the successful application records the new handle in the delivered drawing.

Browser decisions record the account ID from the session. Single-user local mode uses the shared `dev-user` identity. With the CLI, use `cad-revision bundle master.dxf revision.dxf --output-dir bundle --approve-all --reviewer "Shift B"` to label your batch decisions. The CLI label is self-reported. Automatic decisions have a confidence rule and no reviewer. Older bundles may omit the review details and output checksum.

**Manual control points.** Enter each pair as `masterX,masterY:revisionX,revisionY`, using the native units of each drawing. Each CLI command reads the two drawings again. Pass the same points, profile and tolerance to each step. For example, in Bash or Zsh, reuse the picks from an inch master and a millimetre revision:

```bash
points=(--control-points "0,0:50.8,0" "10,0:304.8,0")
cad-revision diff master.dxf revision.dxf "${points[@]}"
cad-revision dry-run master.dxf revision.dxf "${points[@]}"
cad-revision bundle master.dxf revision.dxf "${points[@]}" --approve-all --output-dir ./bundle
```

The same points work with `align`, `compare`, `explain` and `apply`. If a pair starts with a minus sign, attach it to the flag, for example `--control-points=-10,0:-203.2,0`. Repeat the flag to add more pairs. Anchored comparisons use a tolerance of 1 master drawing unit by default. Set `--tolerance` on each comparison command to review and deliver at a different precision. For a manually aligned bundle, `run_metadata.json` stores the points, units, tolerance and profile under `comparison_config`. The fitted transform is in `alignment_result.json`.

### Web App

Open `diff_overlay.dxf` in your CAD viewer and toggle `AI_ADDED`, `AI_REMOVED`, `AI_MODIFIED` and `AI_MOVED` in the layer panel. Modified entities appear in both positions or shapes. Moved entities appear at their revised position with a line connecting the old and new centers. The overlay copies the detected entities from the source drawings, including elevations, curve planes and block definitions. Revision geometry is shown in master drawing units with the accepted alignment applied.

For `cad-revision apply`, choose an output DXF separate from both input drawings. For `diff`, `dry-run`, and `bundle`, choose an output directory whose report and overlay filenames are distinct from both inputs. The CLI checks file identity, including links, before it publishes the generated files. Concurrent publishers to the same directory may receive a reservation error. Retry when the other export finishes. If its process was killed during publication, verify it has stopped and inspect the delivered files before removing the empty `.cad-revision-publishing` directory and rerunning the export.

In the review list, use the arrow keys to move between change rows. Enter or Space on a row toggles its decision when eligible. Tab to a specific **Approve** or **Reject** button and press Enter or Space to submit that button’s action. A low-confidence change requires alignment refinement before approval.

If a decision response is lost, repeat the same **Approve**, **Reject**, or bulk action. The workstation recovers the recorded decision and any bundle already produced from it. If another decision arrived first, the workstation shows the current decisions for you to check before continuing. If the comparison itself was replaced, upload the intended revision again.

API clients can pass the latest `review_token` to `POST /api/revision/approve`. Retry a lost response with the same token and the same ordered list of operation IDs and actions. An exact retry returns the original decision state while it is current, preserving reviewer attribution and timestamps. A superseded request returns HTTP 409 with `detail.current_review` containing the current decision snapshot, or null if the comparison was cleared. Its `comparison_token` identifies the original diff. Clients that omit the review token submit an unconditional decision.

If the browser loses the response to Apply, click **Apply** again. Within the same live session and review, the retry recovers the original receipt and byte-identical ZIP, including a diagnostic or partial result. After a confirmed response, choosing **Review decisions** and applying again starts a new run.

API clients can send an `Idempotency-Key` header to `POST /api/revision/apply`. Reuse the same key for retries of a single action. Include the `review_token` returned by the latest diff or approval in the JSON body to bind the first attempt to the review you saw. A keyed receipt includes the review token and the ZIP’s `bundle_sha256`. A superseded key, changed review or source, or unavailable verified ZIP returns HTTP 409. Start a fresh review when the source or decisions change. An unkeyed Apply creates a fresh run. Keys live with the running session.

After applying reviewed changes in the browser, download the ZIP for the displayed run ID. A partial run includes a partial drawing and the operation receipt. A run where every approved operation failed includes the receipt and comparison reports. Choose **Review decisions** to return to the operation list. Changing the revision, alignment or approvals requires a new apply before downloading. Sessions created by older versions can recover matching receipts and their run-specific drawing; apply again to regenerate the full archive.

The web revision workflow is a 5-step wizard in the **Compare** tab:

1. **Upload** — Upload a revision DXF to compare against the current master
2. **Align** — Automatic alignment (or manual control points if confidence is low)
3. **Review** — Approve or reject each detected change
4. **Apply** — Apply approved changes to produce a new DXF
5. **Download** — Download a bundle (.zip) containing the updated master, diff overlay, changelog, and metadata

### Troubleshooting

- **Different drawing units** — The comparator reads both DXF `$INSUNITS` headers and converts revision geometry and control points into master units. For example, to pair master X = 10 inches with revision X = 304.8 millimetres at Y = 0, enter `10,0:304.8,0`. If one drawing is unitless, set its actual units before comparison. If both are unitless, alignment uses raw coordinates. Python callers supplying native revision coordinates can set `AlignmentConfig(control_point_units="native", ...)`. The default for existing Python configurations is master-unit anchors.
- **Partial revisions** — Revision contains only a subset of the drawing → alignment may fail. Use manual control points (`--control-points` in CLI, or the manual alignment UI in the web app).
- **Xrefs and dynamic blocks** — Check DXF link coverage separately with [the reference report](#check-external-dxf-references). Ordinary comparisons use host geometry and warn about external inserts. Dynamic block behavior remains unsupported.

## Protected Layers

By default, these layers are protected and cannot be edited:
- `TITLE`
- `TITLEBLOCK`
- `SEAL`
- `REVISION`

Customize via environment variable:
```bash
CAD_PROTECTED_LAYERS=TITLE,TITLEBLOCK,SEAL,REVISION,CUSTOM_LAYER
```

The editor protects layers locked in the DXF as well as the configured layer names. An edit targeting a protected layer is blocked, including an insertion on that layer. If a proposal contains other edits, deselect the blocked operation and choose **Review Selected** in the browser or **Apply Selected** on the desktop.

## Observability (OpenTelemetry)

Optional distributed tracing for pipeline performance insights. Off by default, CI-safe (no network calls when disabled).

### Enable

```bash
# Install OTel extras
pip install -e ".[otel]"

# Enable console exporter (prints spans to stdout)
OTEL_ENABLED=1 python scripts/smoke_test.py

# Send to an OTLP collector (Jaeger, Grafana Tempo, etc.)
OTEL_ENABLED=1 OTEL_EXPORTER=otlp OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317 python scripts/smoke_test.py

# GCP Cloud Trace (production)
OTEL_ENABLED=1 OTEL_EXPORTER=gcp-trace python scripts/smoke_test.py
```

### Spans Emitted

| Span Name | Attributes |
|-----------|------------|
| `cad.load_dxf` | `cad.file.name`, `cad.entities.count`, `cad.layers.count` |
| `cad.build_context` | `cad.entities.count` |
| `cad.run_planner` | `cad.mode`, `cad.ops.count` |
| `cad.validate` | `cad.ops.count`, `cad.validation.valid`, `cad.validation.blockers` |
| `cad.apply_changeset` | `cad.ops.count`, `cad.ops.success_count` |
| `cad.save` | `cad.save.output_basename` |
| `cad.revision_note` | `cad.revision.layer` |

**Privacy:** No full file paths, no drawing text content, no API keys are ever included in span attributes.

### Environment Variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `OTEL_ENABLED` | _(unset)_ | Enable tracing (`1`, `true`, `yes`) |
| `OTEL_EXPORTER` | `console` | Exporter type: `console`, `otlp`, or `gcp-trace` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | _(unset)_ | OTLP collector URL |

## Architecture

### Request Flow

```
User Prompt
  → ObjectiveClassifier (2-axis: RequestClass × ObjectiveTag)
  → StrategyRegistry (maps classification → StagePipelineDefinition)
  → StageExecutor (runs ordered stages: deterministic + LLM)
  → ResponseBuilder (PlatformResponse envelope)
```

For **edit requests**, the stage pipeline includes:
```
Planner → ChangeSet → Validator → Preview → EditEngine → Save-As DXF + RevisionNotes
```

For **analysis requests** (compliance, health, takeoff, summary, RFI, zones), the pipeline runs deterministic extractors without the edit flow.

### Two-Axis Intent Classification

Every prompt is classified on two independent axes:

1. **RequestClass** — *what* the user wants done: `edit`, `analyze`, `compare`, `query`, `generate`
2. **ObjectiveTag** — *why* they want it: `compliance`, `coordination`, `documentation`, `estimation`, `quality`, `general`

The `StrategyRegistry` maps each (RequestClass, ObjectiveTag) pair to a `StagePipelineDefinition` — an ordered list of `StageHandler` implementations.

### Agent Mode

The built-in `mock-agent` exercises an offline tool loop. A custom agent provider can use
`ToolExecutor` to query drawing entities, check protected layers and accumulate proposed edits.
The standard chat adapter requests structured operations in a single completion per planning attempt.

## Project Structure

```
cad-dxf-agent/
  src/cad_dxf_agent/
    app.py                  # Desktop entry point
    settings.py             # Env-based configuration
    otel.py                 # OpenTelemetry bootstrap
    core/                   # 41 modules — DXF I/O, validation, editing, analysis
    llm/                    # 22 modules — intent classification, planning, agent loop
    models/                 # 30 Pydantic schemas
    cli/                    # cad-analyze and cad-revision
    ui/                     # PySide6 desktop UI
  web/
    frontend/               # React + Vite SPA (local or self-hosted)
    backend/                # FastAPI web backend
  tests/
    unit/                   # ~3600 unit tests
    integration/            # ~100 integration tests
    web/                    # ~420 web API tests
    eval/                   # ~240 eval scorecard tests
    e2e/                    # ~33 end-to-end tests
    benchmark/              # ~19 performance benchmarks
    gui/                    # ~10 PySide6 UI tests
    property/               # ~7 fuzz/property tests
    smoke/                  # ~7 smoke tests
  scripts/
    smoke_test.py           # Standalone smoke test
  000-docs/                 # All project docs (60+ files)
```

## Documentation

The [documentation index](000-docs/000-INDEX.md) covers root documents and
[after-action reports](000-docs/000-aars/) in one chronological sequence.
Use the [report template](000-docs/000-AA-TMPL-after-action-report.md) at milestone close.

Key references:
- [V1 Blueprint](000-docs/007-AT-ARCH-v1-blueprint.md) — architecture, module map, scope
- [ADR: Local-First Architecture](000-docs/004-AT-ADEC-local-first-architecture.md)
- [ADR: LLM Plans, Not DXF Edits](000-docs/005-AT-ADEC-llm-plans-not-dxf.md)
- [ADR: AI Revision Notes on Safe Layer](000-docs/006-AT-ADEC-ai-revision-notes.md)

## License

Apache-2.0 — see [LICENSE](LICENSE).
