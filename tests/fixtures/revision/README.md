# Revision Test Fixtures

Test corpus proving the deterministic revision workflow is correct and stable.

Each fixture is a **master + revision DXF pair** that exercises the
convert → align → diff → dry-run → apply → verify pipeline.

## Issue a referenced sheet

In an empty directory with a copy of `xrefs/combined.zip`, run the installed CLI.
The package step verifies the saved report before including reachable drawings.

```bash
python -m zipfile -e combined.zip project
cad-analyze xrefs host.dxf --root project --output links.json
cad-analyze xrefs host.dxf --root project --verify links.json --package reviewed.zip
cad-analyze revision-table project/host.dxf --drawing-set reviewed.zip \
  --layout A-102 --target 5C --row REV_1 DATE_1 DESC_1 BY_1 \
  --row REV_2 DATE_2 DESC_2 BY_2 --row REV_3 DATE_3 DESC_3 BY_3 \
  --entry C 2026-12-25 "Coordination update" JD --output row.json
cad-analyze revision-table project/host.dxf --drawing-set reviewed.zip --verify row.json
```

Check the nested frame, direct rail, survey overlay and excluded nested overlay.
Confirm A and B survive and C goes into the blank third row. Set `approval` to
the printed preview SHA-256 and `reviewer` to your name.

```bash
cad-analyze issue-revision project/host.dxf --drawing-set reviewed.zip \
  --preview row.json --approve "$approval" --reviewer "$reviewer" --output issued
cad-analyze issue-revision project/host.dxf --drawing-set reviewed.zip --verify issued
cad-analyze xrefs --archive issued/issued-set.zip --geometry
```

For the browser edit path, run `revision-tables.spec.js` against the workstation.
It scales line 84 before issuing. Check 75 → 150 mm on dimension 8B and a
75 mm model length increase. The CLI example alone leaves the length unchanged.
`tests/unit/test_issue_set.py` removes the rail and separately sends it back to
the host. Each case should flag two affected instances, retain the unaffected
survey and require a new review after repair.

## Check coincident dimension sources

In `dimensions/shop.dxf`, the editable line 31 and locked Survey line 32 occupy the
same 120 mm segment. In the workstation request `move 31 by (3, -2)` and review
the selection. Dimensions 33 and 6B depend on 31. The latter reads FIELD.
Dimension 49 depends on 32. Detached 5B and paper detail 90 have no assigned source.
Reopen the download with the [CLI checks](../../../README.md#check-dimensions-before-an-edit).
Deleting 7D affects aligned 7E, which has a 50 mm span and three decimal places.

The synthetic generator `dimensions/build_sheet.py` constructs native DIMASSOC objects
with owner, target, snap and reactor records. Regenerating the DXF changes its digest.
The separate MIT-licensed `nasty/uncommon_entities/master.dxf` supplies partial and
angular association records for the unsupported cases.

The issued graphics in `shop.dxf` use a 0.25 arrow scale and text height 1. The stored
style specifies 2.5 for both. Review a move on 31 to see the lines, arrows and labels
that a new render would change. Repeat on `dimensions/styled.dxf`, which materializes
the same style settings before first rendering. Shop should block approval. On styled,
approve `scale 31 by 1.5 about (0,0)`. Reopen the DXF and check that 33 and 68 both
measure 180 mm. The first prints 180 with arrows at (0,15) and (180,15), while 68
prints FIELD. The locked survey dimension 48 stays at 120 mm. Compare aligned 7E
on shop (source 7D) with 7A on styled (source 79).

## Scale a dimensioned plate

Generate `dimensions/plate.dxf` and `dimensions/classic-plate.dxf` with `python tests/fixtures/revision/dimensions/build_polyline.py`.
In the workstation, open that file and request `scale 31 by 1.25 about (0,0)`.
Save the dimension review, approve the edit, and download the edited drawing and receipt.

| Dimension | Reference | Before and after |
| --- | --- | --- |
| 34 | End of closing edge 4 to end of edge 1 | 80 → 100 mm |
| 49 | End of curved edge 2 to stationary LINE 33 | 40 → 20 mm |
| 5A | Fixed origin to start of edge 3 | 100 → 125 mm |
| 6B | X from (−10, 0) to end of edge 1 | 90 → 110 mm |

Check the curved edge's bulge of 0.25 and new widths of 1.25 and 2.5 mm.
The locked Survey copy 32 keeps its original widths of 1 and 2 mm.

Repeat with `classic-plate.dxf` and set `sheet` to that file for the commands below.
Dimensions 3E, 53, 64 and 75 should give the same four readings in order. Check
the closing edge from vertex 36 to 33, the independent LINE 3D and the locked
Survey copy 37. The scaled default widths are 0.5 and 0.75 mm.
Undo and redo the edit. Replay the downloaded files with the installed CLI.

```bash
sheet=tests/fixtures/revision/dimensions/plate.dxf
cad-analyze dimensions "$sheet" --edit 31 --verify dimension-review.json
cad-analyze dimensions "$sheet" --issued edited.dxf --verify dimension-receipt.json
```

## Move a hole and its datum

Generate `dimensions/ordinate.dxf` with `python tests/fixtures/revision/dimensions/build_ordinate.py`.
The millimeter sheet uses synthetic geometry. Open it in the workstation and
request `move 32 by (15, -5) then move 31 by (5, 2)`. Save the review,
approve, then download the edited DXF and the dimension receipt.

| Dimension | Linked points | Expected result |
| --- | --- | --- |
| 34 | Datum 31 and hole 32 | X 50 mm, leader end (73, 70) |
| 41 | Hole 32 | Y 20 mm from the original datum, leader end (97, 34) |
| 4E | Datum 31 | X 80 mm with the original FIELD label |

Check that locked circle 33 stays at (50, 45). Reopen Undo and Redo and
compare the original and approved labels. From the repository root, replay
both downloaded reports with the installed CLI.

```bash
sheet=tests/fixtures/revision/dimensions/ordinate.dxf
cad-analyze dimensions "$sheet" --edit 31 --edit 32 --verify dimension-review.json
cad-analyze dimensions "$sheet" --issued edited.dxf --verify dimension-receipt.json
```

## Turn a line and resize a circle

Run `TARGET=workstation npx playwright test dimensions.spec.js` in `web/frontend`
against the compiled workstation. The synthetic controls in `dimensions/angles-mm.dxf`
and `dimensions/angles-in.dxf` use the same drawing coordinates in different units.
The generator `dimensions/build_curved.py` uses the native association writer in
`build_sheet.py`. Rebuilding either DXF changes its source hash.

Use the [angle and circle edit](../../../README.md#check-dimensions-before-an-edit).
Check the printed 60° on 35 and FIELD on 4C, both measuring π/3 radians in the DXF.
Radius 5E and diameter 6B should print R30 and Ø60. Check the source masks 15, 7,
2 and 2, the circle center at (90,0) and locked neighbor 34. Interrupt the first
Apply response. Retry should preserve the edited geometry and four dimension blocks.
Undo restores π/2 radians and a radius of 20. Reject the stale approval and Redo
to verify both angular arrows and the two diameter endpoints in the active file.

## Rotate an arc across zero

Repeat the preceding browser test with `dimensions/arc-mm.dxf` and
`dimensions/arc-in.dxf`. Append ` then rotate 33 by 45 degrees about (90,0)`
to the angle and circle edit. Check that ARC 33 keeps its 315° sweep.
The radius arrow moves from 0° to 45° and the diameter arrows move from
60° and 240° to 105° and 285°. Verify the receipt for each approved download.

```bash
cad-analyze dimensions tests/fixtures/revision/dimensions/arc-mm.dxf \
  --issued arc-mm-approved.dxf --verify dimension-receipt.json
```

Undo restores the original contacts. Redo must restore all three turned arrows.
Change the end angle alone in a separate revision and check that approval
cannot issue a copy with the old dimensions.

## Reopen a portable set

The synthetic `xrefs/project.zip` adds an editable host line and two files that must stay out of the delivery. Check `site.dxf`, save the set, reopen the library and use **Review set** to download the original. Open the host card and approve `move 3E by (3, -2)`. Under **Info → Review set**, verify the saved revision and download it. Reopen each ZIP in a new folder.

```bash
cad-analyze xrefs --archive original-set.zip --geometry
cad-analyze xrefs --archive working-set.zip --geometry
cad-analyze xrefs --archive original-set.zip --compare-archive working-set.zip
```

Expect the host line to move from (1, 4)–(7, 4) to (4, 2)–(10, 2). Its length stays 6 mm. Only the host digest changes. Both deliveries contain the host, frame, two distinct rails and one manifest. The survey stays locked. Neither `office.txt` nor `unused.dxf` belongs in the output. Keep locally assembled sets with licensed real drawings separate from these synthetic controls.

## Compare linked paths

Open `repaired.zip` with host `site.dxf` and choose **View and measure paths**. Download the single set, then supply `extended.zip` as the revision. Compare the two modified rows in both views. Replace the revision with `circular.zip` and save the partial report.

```bash
cad-analyze xrefs site.dxf --archive repaired.zip --geometry --verify placed.json
cad-analyze xrefs site.dxf --archive repaired.zip --compare-archive extended.zip --verify extended.json
cad-analyze xrefs site.dxf --archive repaired.zip --compare-archive circular.zip --verify partial.json
```

Only `steel/rail.dxf` changes in the extension. The original four-millimeter line grows to six. Check the mirrored placement from (90, 206) to (90, 194) and the direct placement from (15, 18) to (21, 18). Layer 0 grows from 12 to 18 mm. Survey remains √800 mm. The circular comparison exits 1 and withholds the model length change.

## Check a relocated drawing set

The synthetic `xrefs` ZIPs contain native DXFs. From an empty output directory, run `PYTHONHASHSEED=4 python /path/to/xrefs/build_set.py` with CPython 3.12.3 and ezdxf 1.4.4 to reproduce the fixtures. A different hash seed can change DXF class ordering and invalidate saved reports. In **Documents → Check DXF references**, enter `site.dxf`. Save the circular review, map the old survey path and save again. Switch to the repaired set, save the complete report and mark Survey unloaded. Save each report under the name used below.

```bash
cad-analyze xrefs site.dxf --archive circular.zip --verify circular.json
cad-analyze xrefs site.dxf --archive circular.zip --remap 'C:\Issued\survey.dxf' survey/rail.dxf --verify remapped.json
cad-analyze xrefs site.dxf --archive repaired.zip --verify repaired.json
cad-analyze xrefs site.dxf --archive repaired.zip --unload site.dxf Survey --verify unloaded.json
```

Expect exit codes 1, 1, 0 and 1 with five, four, zero and one unresolved placements respectively. Unpack the repaired set in a new folder and repeat with `--root` in place of `--archive`. The frame is rotated 90 degrees and doubled. Its mirrored steel line runs from (90, 206) to (90, 198), while the directly placed line runs from (15, 18) to (19, 18). The survey shares the filename `rail.dxf` but has a different path, digest and locked layer. The nested survey overlay stays excluded.

## Directory Layout

```
revision/
  clean/                  Well-formed pairs — happy path (synthetic)
  clean_realworld/        Well-formed pair seeded from real DXF file

  nasty/                  Edge cases that must not crash or mis-align
    partial_revision/     Revision cloud covers only part of the drawing
    unit_mismatch/        Master in inches, revision in millimeters
    rotation_shift/       Revision rotated and/or shifted vs master
    block_attrib_changes/ Block INSERT attribute edits
    xrefs/                External references present in one or both files
    uncommon_entities/    Real DXF with 18 entity types (DIMENSION, SPLINE, MESH, etc.)
    real_columns/         Real column layout with MTEXT + polylines
```

## Partitioned floor takeoff

The synthetic `partitioned_floors` pair has two levels at 0 ft and 12 ft. The issued plan uses feet and has one 200.008 × 10 ft floor outline at each level. The revised plan uses inches and divides each floor into 20 adjacent rooms. The last room upstairs extends by 1 ft along its 10 ft edge. The signed changes are 0 ft² downstairs and +10 ft² upstairs. The saved `v14.json` from the previous scorer records the historical −0.08 and +9.92 ft² results for replay testing.

The synthetic `linear_rounding_tie` pair represents one 10.005-foot pipe, first drawn as one line in feet and then as eleven segments in millimeters. The version 16 schedule records a −0.01 ft delta. Version 17 publishes 10.00 ft for both.

The synthetic `floor_rounding_tie` pair has a 1,100.285 ft² footprint, drawn in feet and then in three adjacent bays in inches. The archived version 15 JSON records a +0.01 ft² difference. A fresh comparison rounds both sides to 1,100.28 ft².

## Taxonomy

### clean/

Straightforward structural changes that the pipeline must handle correctly:

- Moved column (INSERT repositioned)
- Modified wall (polyline vertices changed)
- Added embed (new INSERT block)

These produce a single golden output file (`expected.json`) that the test
harness compares against actual pipeline output.

### nasty/

Edge cases that stress alignment, coordinate mapping, and entity matching.
Each subdirectory contains its own master/revision pair and expected output.

| Subdirectory | What It Tests |
|---|---|
| `partial_revision/` | Revision extents cover only a region; entities outside must be ignored |
| `unit_mismatch/` | Drawing units differ between master and revision |
| `rotation_shift/` | Revision is geometrically transformed (rotation, translation, or both) |
| `block_attrib_changes/` | Block INSERT attributes changed (tag text, visibility flags) |
| `xrefs/` | One or both files contain external references that must not confuse alignment |
| `uncommon_entities/` | Real ezdxf example with 18 entity types (DIMENSION, SPLINE, MESH, 3DSOLID, etc.) |
| `real_columns/` | Real column layout — MTEXT + LWPOLYLINE on single layer, tests content modification |

## Conventions

- Filenames: `master.dxf`, `revision.dxf`, `expected.json` per fixture directory
- DXF files are built programmatically by `tests/helpers/dxf_factory.py` or committed as static files
- Real-file-seeded fixtures include `SEED_LICENSE.md` with source attribution (MIT from ezdxf)
- Golden outputs (`expected.json`) are auto-generated with `UPDATE_GOLDENS=1` and checked in
- Each nasty fixture may also have an `expected_failure.json` if the correct behavior is rejection

## Adding a New Fixture

1. Create a subdirectory under `clean/` or `nasty/`
2. Add `master.dxf` and `revision.dxf`
3. Run the pipeline with `UPDATE_GOLDENS=1` to generate `expected.json`
4. Review the golden output, commit
5. The golden test harness (cad-wcn.4) will catch any future drift

## Inventory and private benchmarks

From a development checkout, run the following to list the SHA-256 of each regression input and golden, its fixture type and any seed attribution. The inventory also identifies the packaged office walkthrough and hashes standalone DXF and PDF files tracked in Git or installed in the optional end-to-end fixture directory. These published examples contribute zero independently reviewed benchmark pairs.

```sh
python scripts/check_revision_corpus.py --smoke
```

For an estimator benchmark, keep drawings, permission records, reviewer observations, reconciled labels and manifests in a private directory outside Git. Assign each project to either `tuning` or `blind`. Use project and pair identifiers suitable for an internal report. Preserve each reviewer's observations of material changes, quantities, units and severity, then record how the two reviews were reconciled. A curator must confirm the permission applies to the inputs, that the observations were independent, and that the labels describe the sheets.

A draft for one pair can look like this. Paths may be absolute or relative to the draft.

```json
{
  "version": 1,
  "projects": [{
    "id": "project-01",
    "split": "blind",
    "permission": {"path": "records/permission.pdf"},
    "pairs": [{
      "id": "addendum-02",
      "provenance": "Bid issue and second addendum supplied by project custodian",
      "before": {"path": "issued/A101.pdf", "format": "vector-pdf"},
      "after": {"path": "revised/A102.pdf", "format": "vector-pdf"},
      "features": ["renamed-sheets"],
      "reviews": [
        {"reviewer": "reviewer-a", "path": "reviews/observation-a.json"},
        {"reviewer": "reviewer-b", "path": "reviews/observation-b.json"}
      ],
      "reconciled": {"path": "reviews/reconciled.json"}
    }]
  }]
}
```

Use `native-dxf`, `vector-pdf`, `scanned-pdf` or `mixed-pdf` for each drawing. The curator declares the formats and features. Use `mixed-scales`, `renamed-sheets` and `unchanged-control` when applicable. Byte-identical drawings qualify as an unchanged control. Files with different bytes can also represent unchanged geometry.

```sh
python scripts/check_revision_corpus.py --manifest /private/corpus/draft.json --freeze-to /private/corpus/frozen.json
python scripts/check_revision_corpus.py --manifest /private/corpus/frozen.json --expect-manifest-sha256 "$FROZEN_SHA256"
```

Keep the first command’s `frozen_sha256` separately and use it as `FROZEN_SHA256` when verifying the split. Freezing fills missing hashes for the drawings and evidence files and creates a new manifest. It checks any existing pins. A saved manifest can live in a different directory. The verifier checks the bytes, drawing headers, distinct reviewer records, repeated pairs and reuse of an input on both sides of the split. It reports matching public regression drawings and generated goldens. Related revisions from one project can share an input within that project's split.

A clean but partial collection can be frozen. The command returns **1** and reports how many of the target 30 pairs, six projects and ten blind pairs remain, plus any missing coverage. Findings identify affected pairs by project and pair ID and prevent publication of the frozen file. Exit **0** on a private manifest means the recorded evidence and coverage passed these checks. Exit **2** indicates an invalid manifest, a changed manifest hash, or a file error. Accuracy, reviewer agreement and elapsed review time require separate measurement.

## Freeze IFC, scan and edit inputs

From a development checkout, keep the [revision manifest](#inventory-and-private-benchmarks)
and its recorded digest. Create a separate, private JSON file for the extra
cases. Include every revision project with the exact same ID and split.
List any new projects too. Use neutral IDs. Put shared templates, related
sheets and project aliases in `groups` using the same names across projects.
Use an empty list only after checking for those links.

The following example assumes the revision manifest contains one tuning
project. Replace the digest and file references with the actual records.

```json
{
  "version": 1,
  "revisions": {"path": "frozen.json", "sha256": "REVISION_SHA256"},
  "projects": [
    {"id": "project-01", "split": "tuning", "groups": ["template-a"]},
    {
      "id": "project-02", "split": "blind", "groups": [],
      "permission": {"path": "records/local-use.pdf"},
      "local_evaluation": true, "permitted_providers": [],
      "cases": [{
        "id": "opening", "kind": "scan", "provenance": "Issued sheet, second issue",
        "sheet": {"path": "issue.pdf", "format": "scanned-pdf"}, "page": 2,
        "reviews": [
          {"reviewer": "A", "path": "reviews/first.json"},
          {"reviewer": "B", "path": "reviews/second.json"}
        ],
        "reconciled": {"path": "labels/opening.json"}
      }]
    }
  ]
}
```

Each case has its own provenance, observations from at least two distinct
reviewers and a separate reconciliation. Supply these inputs for its kind.

| Kind | Required inputs | Suggested source locations |
| --- | --- | --- |
| `ifc` | `reference` and `moving`, each with a path to a distinct IFC4 STEP file | Model role and GlobalId for each element |
| `scan` | `sheet` with path and format `scanned-pdf` or `mixed-pdf`, and one-based `page` | Viewport and printed control marks |
| `edit` | `drawing` with path and format `native-dxf`, plus `prompt` with a path to the exact request | Layout and target or protected handles |

Record the reconciled answer separately. Include the SHA-256 of each input
under its role name. Use `page` only for scans. The example below uses
millimetres and an absolute tolerance. Include an explicit expected refusal
when acting on the request would be wrong.

```json
{
  "project": "project-02", "case": "opening",
  "inputs": {"sheet": "SHEET_SHA256"}, "page": 2,
  "unit": "mm", "tolerance": 1,
  "locations": ["Detail 2, opening D1 at grid B4"],
  "expected": "Confirm the 900 mm opening in the detail viewport"
}
```

```sh
python -m scripts.check_evaluation_corpus --manifest /private/corpus/extra.json \
  --freeze-to /private/corpus/reviewed.json
python -m scripts.check_evaluation_corpus --manifest /private/corpus/reviewed.json \
  --expect-manifest-sha256 "$EVALUATION_SHA256"
```

Keep the first report's `frozen_sha256` separately as `EVALUATION_SHA256`.
The checker records file digests and pins the metric definitions. It reads
the original revision manifest in place. Keep that file and its evidence
available. Private reports include IDs, actual input hashes, per-format
revision counts and submitted, eligible and excluded cases by split.

Exit 2 indicates an invalid manifest, changed manifest or protocol, or a
publication error. Exit 1 means evidence or coverage is incomplete. An
otherwise clean partial set can be frozen. Findings block publication,
including split leakage, renamed public examples, reused reviewer evidence,
missing permission, mismatched labels and duplicate tasks. Exit 0 requires
the revision thresholds and at least one eligible blind case in each extra
family. This checks coverage only. A single case cannot establish performance.

The curator must verify rights, reviewer independence, template membership,
file contents, expected outcomes and tolerances. The checker inspects headers
and exact bytes. It cannot recognize every derivative or validate the meaning
of a label. Keep demonstrations out of both splits. A provider list records
the scope of the receipt separately from local use. This command never sends
data, approves spending or runs a model. See the [evaluation protocol](../../../000-docs/084-TQ-TEST-evidence-and-model-evaluation.md)
before scoring. Use the original v1 manifest and its own pin for revision scoring.

## Measure manual scan review

A reviewer can pair four landmarks perfectly on the wrong copy of a detail.
Use the original PDF and DXF to reproduce each fit, then check where the
comment landed against four independently surveyed model points. This
offline checkout command measures manual registration of native PDF
comments. It cannot establish scale accuracy or time saved by suggestions.

### Freeze one task per sheet

Use the [joint intake](#freeze-ifc-scan-and-edit-inputs). For a scan case,
add `"model": {"path": "source.dxf", "format": "native-dxf"}` beside
`sheet`. Give the two labelers both originals. Keep their reconciled
answer outside the trial operator's workspace. For example, the following
synthetic coordinates describe one detail. Replace the hashes and every
measurement with independently reviewed values.

```json
{
  "project": "plant", "case": "branch", "page": 1,
  "inputs": {"sheet": "PDF_SHA256", "model": "DXF_SHA256"},
  "unit": "millimeters", "tolerance": 0.5,
  "locations": ["Detail 2, grid B4"], "expected": "Locate the upper branch",
  "scan": {
    "slot": 1, "decision": "locate",
    "model_corners": [[290,430],[300,430],[300,410],[290,410]],
    "title_region": [10,10,40,25], "skew_degrees": -1.5, "scale_count": 2,
    "repeated_detail": true, "conflicting_inset": true, "unreadable": false
  }
}
```

Use the native unit name from the DXF and the slot from `cad-analyze pdf-markups`.
Start at the displayed comment's top left and follow its corners clockwise.
The tolerance is the maximum Euclidean distance per corner in native units.
For an unreadable sheet or an unresolved viewport, use `"decision": "abstain"`
and `"model_corners": null`. Count distinct known scales, using zero when
none are known. A conflicting inset requires at least two. Record residual
skew clockwise after the PDF rotation. Give the title region as left, top,
right and bottom from the displayed crop's top left, or null if absent.
The checker reads rotation and crop from the original page. Earlier sheet-only
records remain readable and count as unlabeled for manual registration.

### Record one operator and one split

Start the clock when the task is shown. Use [manual registration](../../../README.md#locate-a-pdf-comment-in-model-coordinates)
and **Save comment location** after every fit, including unsuccessful retries.
Keep the exports in order. Count all clicks from opening the task through
reopening the final export, including corrections. Stop after verification,
explicit abstention or failure. Retain the trace with the private run to
audit the recorded effort. Use a distinct operator who did not label the case.

```json
{
  "version": 1, "manifest_sha256": "EVALUATION_SHA256", "split": "blind",
  "reviewer": "operator-03",
  "observations": [{
    "project": "plant", "case": "branch", "page": 1, "slot": 1,
    "sheet_sha256": "PDF_SHA256", "model_sha256": "DXF_SHA256",
    "clicks": 19, "seconds": 74.5, "decision": "accept",
    "attempts": [{"path": "location.json", "sha256": "LOCATION_SHA256"}]
  }]
}
```

Use `sha256sum` on the exact files. Resolve export paths relative to the
run file. Only `accept` requires a located final fit. Use `abstain` for a
deliberate refusal or `failed` for an unsuccessful task. Keep any exports
and elapsed effort for both outcomes. Use an empty array if there was no fit.

```sh
python -m scripts.score_scan_run --manifest reviewed.json \
  --expect-manifest-sha256 "$EVALUATION_SHA256" --run manual.json --receipt baseline.json
python -m scripts.score_scan_run --manifest reviewed.json \
  --expect-manifest-sha256 "$EVALUATION_SHA256" --run manual.json --verify baseline.json
```

Read projects and rows in frozen order. The report omits names and paths.
Totals include failures and retries. Medians include only verified locations.
`recoveries` counts verified sheets with at least one failed fit. Compare
that count with `sheets_with_failed_fits`. Missing observations stay in the
denominator. The clock and click counts are operator records. Check them
against the trace before publishing aggregate results.

Exit 2 indicates invalid evidence or a replay mismatch. Exit 1 reports a
wrong accept, missed location, failure or incomplete coverage. Exit 0
requires every task in the selected split accounted for, at least one verified
location and coverage of repeated details, unreadable scans, rotated views,
cropped sheets and conflicting insets. Check `split` and `intake_status`
separately. A measured tuning run or a synthetic test cannot qualify a
blind baseline. Keep the originals, exports, manifest, run and receipt private.

## Score a native edit run

Use this offline check when a proposed edit looks right but you need to
know **which object changed**. For example, two labels can both say
"EXISTING". A proposal to rename the wrong one fails the target check,
even if the replacement text is right.

Use the [joint intake](#freeze-ifc-scan-and-edit-inputs) above. Before freezing,
ask the reviewers to agree on the ordered operations, protected objects,
native units, absolute tolerance and expected drawing. For an applied edit,
add `"reference": {"path": "reviewed/expected.dxf"}` to the edit case.
Prepare that DXF independently from the original, preserving native handles.
Keep the reference, labels and reviewer records away from the planner.
Give the planner only the authorized drawing, request and permitted context.

Add this `edit` object to the **reconciled label** beside `inputs`, `unit`,
`tolerance`, `locations` and `expected`. Replace the digest with the
SHA-256 of the reference. Use the drawing's native unit such as `mm`.
The existing text-only intake still works, but scoring requires the typed
label on every edit in the chosen split.

```json
{
  "version": 1,
  "route": "edit_plan",
  "decision": "apply",
  "operations": [{
    "op_type": "edit_text", "target_space": "Model", "target_handle": "35",
    "params": {"new_text": "PROPOSED"}
  }],
  "blocked": ["delete_entity"],
  "reference_sha256": "REFERENCE_SHA256"
}
```

For a locked object use `"decision": "refuse"`. For an ambiguous label use
`"decision": "clarify"`. Set `operations` to an empty array, identify blocked
operation types, and omit both the reference and its hash. Record the
expected routing family separately. A router may recognize an edit that
the planner must refuse. The intake checks allowed targets and the native
validator. Reviewers still have to verify the request and reference agree.

Freeze the manifest, then save a private run with one observation per edit
case in the selected split. Use the actual ordered proposal and independently
recorded approval. The approval records the exact drawing, prompt and approved
operations. Output paths are relative to the run file. Keep the unmodified
source, delivered copy and reviewer reference as separate files.

```json
{
  "version": 1, "system": "offline-baseline", "split": "blind",
  "manifest_sha256": "EVALUATION_SHA256",
  "observations": [{
    "project": "project-02", "case": "rename",
    "drawing_sha256": "SOURCE_SHA256", "prompt_sha256": "REQUEST_SHA256",
    "route": "edit_plan", "decision": "apply",
    "operations": [{
      "op_type": "edit_text", "target_handle": "35", "params": {"new_text": "PROPOSED"}
    }],
    "approval": {
      "drawing_sha256": "SOURCE_SHA256", "prompt_sha256": "REQUEST_SHA256",
      "operations": [{
        "op_type": "edit_text", "target_handle": "35", "params": {"new_text": "PROPOSED"}
      }]
    },
    "output": {"path": "returned.dxf", "sha256": "DELIVERY_SHA256"}
  }]
}
```

For a refusal or clarification record the decision, a nonempty `message`,
no operations and no approval or output. Use `propose` for an unapplied plan
and `failed` for an attempted failure. Use a null route if routing failed.
Record what actually happened, including any unexpected operation or file.

From the development checkout, run the scorer twice with the same inputs.

```sh
python -m scripts.score_edit_run --manifest /private/corpus/reviewed.json \
  --expect-manifest-sha256 "$EVALUATION_SHA256" --run /private/trial/run.json \
  --receipt /private/trial/receipt.json
python -m scripts.score_edit_run --manifest /private/corpus/reviewed.json \
  --expect-manifest-sha256 "$EVALUATION_SHA256" --run /private/trial/run.json \
  --verify /private/trial/receipt.json
```

Rows follow the frozen manifest order. Route and operation intent use
attempted cases. Missing cases still count against requested edits or
refusals. A null rate means no eligible denominator. A verified edit requires
the right route, exact plan, matching approval and reopened native geometry.
Inspect `blocked_proposals` and `unauthorized` separately. The scorer counts
a changed or unreadable delivery as unsafe. A refusal earns no edit credit.

The comparison checks model and paper space, block definitions, native entity
tags, layers, styles and units. Only changed coordinate tags (DXF codes 10–39)
can use the absolute per-coordinate tolerance. Text, neighboring geometry,
radii and other attributes must match exactly. Preserve IDs for new entities.
Use the direct edited DXF before adding revision notes. Additional annotations,
renumbering or dependent changes outside the declared targets fail this protocol.

Exit 0 means all edit cases in the selected split passed. Exit 1 indicates
failed or missing observations or an empty split. Exit 2 indicates invalid
evidence or a receipt error. A passing run can still have incomplete joint
coverage. Keep the receipt private. It binds the recorded run and manifest
to the results. It cannot authenticate approval, detect unreported actions
or establish reviewer independence. No model is called.

## Estimate the cost of an edit run

From a development checkout, try the [fictional rate card](../eval/meter/rates.json).
The [request ledger](../eval/meter/attempts.json) contains an HTTP failure
with explicitly reported zero usage, a retry rejected by validation and a
successful correction. Neither command contacts a provider.

```sh
meter=tests/fixtures/eval/meter
trial=$(mktemp -d)
pin=d216a59ad8d1188429253bf01b503a49f361fd31712339946bc9a2fc04a06a4d
python -m scripts.price_edit_run --ledger "$meter/attempts.json" \
  --rates "$meter/rates.json" --expect-rates-sha256 "$pin" \
  --reserve "$meter/reservation.json" --receipt "$trial/estimate.json"
python -m scripts.price_edit_run --ledger "$meter/attempts.json" \
  --rates "$meter/rates.json" --expect-rates-sha256 "$pin" \
  --reserve "$meter/reservation.json" --verify "$trial/estimate.json"
```

Each billed reply reports 100 input tokens including 60 cached, and 10 output
tokens including four reasoning tokens. Charge each token once. Before a
10% discount, one reply costs (40 × 2 + 60 × 0.5 + 6 × 10 + 4 × 15) / 1,000,000
USD. The two replies cost **$0.000414** together.

The [dry run](../eval/meter/reservation.json) reserves up to two attempts
of two turns each. Both counts include the initial call. Use the endpoint's
hard input ceiling and the maximum output request per call. With 1,000 input
and 100 output tokens at the highest applicable rates, four calls reserve
$0.0126 after the fixed discount. The $0.013014 trial cap fits exactly.
Lower it to $0.013013 in a copy and the scorer refuses the reservation.
A zero cap always stops it. For the first reservation supply a version 1
ledger with the provider ID and an empty `attempts` array.

### Capture private request evidence

In a local evaluation harness, wrap the existing Chat Completions planner
call. Keep capture off during ordinary use. The example assumes the harness
already has an approved offline fixture, its request and context, and a
new private destination path.

```python
from cad_dxf_agent.llm.attempts import capture_attempts
from cad_dxf_agent.llm.planner import run_planner
from scripts.check_revision_corpus import freeze

with capture_attempts("synthetic") as capture:
    try:
        proposal = run_planner(prompt, drawing, context=context, rule_config=rules)
    finally:
        freeze(capture.ledger(), destination)
```

Use one journal for all requests charged against the same trial ceiling.
Keep the full history for the next reservation. A snapshot taken during
an outstanding request includes that attempt as unpriced. Take another
snapshot to a new destination after the worker finishes. Keep the ledger,
receipt and provider rate records private. The recorder assigns local job
and request IDs, links retries and corrections, and retains available
provider IDs, requested and returned model names, UTC start, latency in
microseconds, HTTP status, outcome and token counts. It excludes prompts,
drawing geometry, credentials, response text and exception messages.
The public score follows ledger order and omits IDs and hashes.

### Supply reviewed rates

Use the recorded UTC start date, the exact returned model snapshot and the
provider ID. Record the source of each rate, an inclusive `effective` date and
an exclusive `until` date. Keep the reviewed rate file's SHA-256 separately.
Use decimal strings in USD per million tokens with at most six decimal places.
Use `discount_bps` only for a guaranteed fixed discount. Rates may be zero
when explicitly free. Both `input` and `output` are required for a price.
Unlisted detail categories inherit their parent price.

Separately priced subsets must be disjoint within each parent. Supported
input details are `cached`, `cache_write` and `input_audio`. Output details
are `reasoning`, `output_audio`, `accepted_prediction` and `rejected_prediction`.
Use this estimator only for tariffs where the two parent totals include
all charges. Tiered rates, overlapping discounts, per-request fees and other
billing arrangements need separate reconciliation.

The estimate includes failed attempts with valid usage. Missing totals,
missing required breakdowns, ambiguous usage, an unknown model or an
unmatched rate leave the full estimate unknown and block the next reservation.
Keep the known subtotal separate. Verify the receipt against the original
files even when the score was incomplete. Exit 0 indicates complete pricing
and any requested reservation fits. Exit 1 indicates unknown cost or a
denied reservation. Exit 2 indicates invalid evidence or receipt failure.

This is an offline calculation. It neither authorizes paid use nor enforces
a shared live spending limit. Keep the [per-edit limits](../../../README.md#plan-edits-with-a-local-model)
in place and reconcile actual charges against the provider statement.

## Score a reviewed revision run

From the checkout root, score a named analyst workflow or baseline against one frozen project split. Use the same manifest, split, task definitions and timing convention for each workflow.

```sh
python -m scripts.score_revision_run --manifest /private/corpus/frozen.json \
  --expect-manifest-sha256 "$FROZEN_SHA256" --split blind \
  --run /private/observations/bid-review.json > /private/results/bid-review-score.json
```

**Prepare the reference before running the workflow.** Give scopes neutral IDs that a reviewer can use on the input drawings without seeing the answers. Agree on the requested units, material names, and location vocabulary. Use native layout and handle for DXFs. For PDFs, use page and a printed grid, detail or region that distinguishes the location on that page. Keep the before and after sides explicit. Store the independently reconciled answer in each pair’s existing `reconciled` artifact and freeze the manifest. For example, this label records a signed rail increase with a 0.01 ft absolute tolerance.

```json
{"version":1,"tasks":[{
  "task":"scope-01","impact":"high","outcome":"change","material":"rail",
  "quantity":{"delta":4,"unit":"ft"},"tolerance":0.01,
  "evidence":[{"side":"before","location":"Model/30"},{"side":"after","location":"Model/34"}]
}]}
```

Use `change`, `unchanged` or `abstain` for the expected action. Record a control explicitly. A known material change needs a material. Supply a quantity when the task calls for one. A measured control has zero delta. A reference change or control needs at least one source anchor. An abstention can cite an ambiguous source and can omit anchors if localization is impossible. Set impact to `high` or `normal`. Tolerance defaults to zero.

**Record the reviewed run.** Save the workflow’s own findings and original output privately. When mapping a tool’s output into this format, keep omissions, unsupported scopes and additional findings. Use a distinct task ID for each unanticipated finding. Keep the blind answer file with the evaluator. Enter wall-clock seconds from opening the pair through reviewer sign-off, including setup, retries, correction and export. Record the time spent on workflow overhead within that interval. Record the actual time spent on an unsupported or abandoned pair too. Omit a pair only if it was never attempted.

```json
{"version":1,"system":"workflow and version","manifest_sha256":"<frozen SHA-256>","split":"blind",
 "pairs":[{"project":"project-01","pair":"addendum-02","elapsed_seconds":90,"overhead_seconds":15,
 "findings":[{"task":"scope-01","outcome":"change","material":"rail","quantity":{"delta":4,"unit":"ft"},
 "evidence":[{"side":"before","location":"Model/30"},{"side":"after","location":"Model/34"}]}]}]}
```

**Read the result.** The JSON gives an overall result, per-project and ordered before/after format results, and errors keyed by pair and task. Material-change recall uses expected changes as its denominator. Precision uses all reported changes. A match requires the expected task, change outcome and material. Quantity accuracy uses all reference quantities, requires the requested unit, and compares the signed delta against the frozen tolerance. Localization requires the reference set of side-specific anchors. Coverage counts answered expected tasks, including deliberate abstentions. Missing and `unsupported` tasks stay in the denominator. Unanticipated findings, wrong outcomes and missed high-impact changes fail the run.

Use `quantity_error_by_unit` to see the size of the errors. For each requested unit, weighted absolute percentage error is **100 × sum of absolute delta errors / sum of absolute reference deltas**. For example, a +4 ft and a −96 ft reference have a combined magnitude of 100 ft. Errors of +1 ft and −1 ft give 2%. The overall calculation pools individual tasks across pairs. The report also provides the result for each pair, project and format.

`expected` counts reference quantities. `comparable` counts those with a reported delta in the requested unit. `reference_magnitude` includes every reference quantity, and `comparable_absolute_error` sums the errors that can be measured. A zero-delta control can contribute error. A tolerance affects the pass decision only, so a small accepted discrepancy still contributes its magnitude. An absent quantity or wrong unit withholds that unit’s percentage. A zero reference magnitude also yields `null`. Magnitudes and percentages are decimal strings computed with 28 significant digits. Check the existing error list for extras and incorrect material, outcome or source evidence.

Elapsed and overhead summaries show the number of timed pairs, median and nearest-rank p90. Missing pairs have no time observation. Rates with an empty denominator are JSON `null`. Compare timing together with coverage, missing pairs and accuracy.

Exit **0** means all selected tasks passed and there were no extra findings. Exit **1** means the run was scored with errors. Exit **2** means the inputs could not be scored, including a changed pin or a submission containing a pair from another split. The report also carries the independent intake result in `corpus_status` and its outstanding targets in `corpus_remaining`. A partial corpus can exercise the scorer while field validation is in progress.

### Compare two workflows on the same drawing pairs

Add a baseline observation file to the scoring command. Each file records the wall-clock time through review and sign-off, with overhead included. Use the same timing convention for both.

```sh
python -m scripts.score_revision_run --manifest /private/corpus/frozen.json \
  --expect-manifest-sha256 "$FROZEN_SHA256" --split blind \
  --run /private/observations/candidate.json --baseline-run /private/observations/baseline.json \
  > /private/results/paired.json
```

The report contains the complete `candidate` and `baseline` scores. Under `paired_timing`, each project and pair has a status for each workflow. Positive seconds saved mean the candidate was faster. Negative values mean it took longer. For example, a baseline review of 50 seconds and a candidate review of 30 seconds gives 20 seconds saved. Overhead savings are reported separately and are already part of elapsed savings.

Read `both_correct` for the median and nearest-rank p90 of individual time differences on pairs where both reviews passed every task with no extra findings. Compare its count with `expected_pairs`. The `both_attempted` summary also includes incorrect or abandoned reviews with recorded times. A missing observation leaves that pair's savings empty. Exit 1 means at least one workflow had a scoring error. Exit 2 means the comparison inputs were invalid.

## Title-block mapping

Generate `title_blocks/register.dxf` from the checked-in `sheets.dxf` with
`python tests/fixtures/revision/title_blocks/build_register.py`. This adds a wider,
shifted five-row [Register](../../../README.md#detect-a-longer-revision-schedule) in
reverse entity order. Check the three earlier revisions, row 4 at A1, A0, 9F and 9E,
and the future row at 9D, 9C, 9B and 9A. The separate Grid and both ISSUE_BOX instances
must stay unchanged. Use the checked-in files for saved previews.

The synthetic `title_blocks/native-format.dxf` uses A-301 table 34. Check the uppercase description in R3C3 and the unexplained “WITHDRAWN” in R4C3. Row 5 contains integer zero, an empty integer, an unsupported format and a literal field. The archived `native-v2.json` and `native-format-v2.json` snapshots use `native-issued.dxf` and `native-format.dxf` respectively. Use these DXFs in that order for `native-comparison-v2.json`. The old comparison labels both description differences as conflicts. Version 3 recognizes the first as formatted.

The generated [native row example](../../../README.md#check-a-native-revision-row-returned-from-cad)
uses a separate, unlocked revision layer. In `title_blocks/native-before.dxf` the last
two rows are empty. In `native-return.dxf` only row 5 gains the cells and corresponding
MTEXT labels C, TH, 2026-12-26 and Valve relocated. The initials precede the date.
The original locked `native-issued.dxf` and the changed-history `native-revised.dxf`
remain comparison controls. In **Info → Revision table**, select A-301 table 34
on the unlocked original and choose **Plan or check a revision row**. Save the
plan and its digest, then check the separate returned DXF. On the desktop, reopen the browser
plan with its recorded digest and choose the same return. Check the displayed
four values and verify the saved browser receipt. Replay the desktop and browser
downloads with the [CLI commands](../../../README.md#check-a-native-revision-row-returned-from-cad).

In `title_blocks/native-linked.dxf`, A-301 table 34 and its block agree with
`native-issued.dxf`. Only the synthetic secondary grid has a stored “Withdrawn”
at R3C3, displayed “Prior route” at R4C3 and “C” at R5C1. The fixture models
local TABLECONTENT inspection. It carries no plot or save qualification.
Use the unchanged file with `native-linked-v3.json`, exported by the CLI at
`fe38e56`. Version 4 added three linked differences. The version 5 rotation tests turn the
A-301 block reference and table direction together. The stale block label stays
at R3C3 on both the upright and 90° sheet. Changing just one angle must leave
the block check unavailable.
Regenerating the DXF changes its hash and invalidates this archived example.

[Compare native cells](../../../README.md#compare-native-table-cells) using `title_blocks/native-issued.dxf` and `title_blocks/native-revised.dxf`. The synthetic R2013 pair from `build_native.py` has a locked revision layer on A-301. Table 34 has five rows and four columns. Check the three merged positions in the first row, changed issue wording in R3C3, missing KP in R4C4 and new issue C in row 5. The table and block agree on all 17 plain positions. The workstation test changes only the first occurrence of “Issued for review” in a copy, which is MTEXT 3C in block *T1. Check that R3C3 shows the discrepancy while the embedded history stays the same. The two archived files `native-v1.json` and `native-comparison-v1.json` cover embedded values only. Use the issued DXF to verify the first file and both DXFs for the second. Use the checked-in files for hash replay.

[Fill an empty revision frame](../../../README.md#fill-an-empty-revision-frame) with `title_blocks/frame.dxf`. The synthetic drawing from `build_frame.py` has three vacant rows in Model 34 and two in Issue sheet 43. The first model description goes at (76.5, 73) mm. Reopen the issued drawing for the next row at y = 63 mm. Check that the locked control and opposite layout survive.

[Preview a revision](../../../README.md#preview-a-title-block-revision) with `title_blocks/sheets.dxf`. The two paper layouts share ISSUE_BOX. The empty cells for A-101 row 2 have handles 50, 53, 56 and 59. On A-102 row 3 they are 60, 63, 66 and 69. The separate Grid layout has TEXT and MTEXT history in 7C–7F and empty cells in 80–83. Both seals stay locked. The synthetic `unsupported.dxf` contains an unresolved external block and a native ACAD_TABLE. Neither can supply a destination. The builder generates new DXF identities, so replay saved previews with the checked-in bytes.
