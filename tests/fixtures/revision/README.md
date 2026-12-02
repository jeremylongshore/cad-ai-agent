# Revision Test Fixtures

Test corpus proving the deterministic revision workflow is correct and stable.

Each fixture is a **master + revision DXF pair** that exercises the
convert → align → diff → dry-run → apply → verify pipeline.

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
