# CAD coordination architecture

**Proposed under `cad-dxf-agent-bnf.3`.** The baseline is main at `b9c817d`.
Use the [requirements](081-PP-PROD-cad-coordination-requirements.md) for acceptance
and the [boundary decisions](083-AT-ADEC-bim-and-agent-boundaries.md) for open choices.

## Existing responsibilities

| Owner | Current implementation | Boundary to retain |
| --- | --- | --- |
| Drawing I/O | [DXF reader](../src/cad_dxf_agent/core/dxf_reader.py) and [writer](../src/cad_dxf_agent/core/dxf_writer.py) | Native handles and original bytes stay traceable. |
| Planning and approval | [Router](../src/cad_dxf_agent/llm/intent_router.py), [validators](../src/cad_dxf_agent/core/validators.py) and [edit engine](../src/cad_dxf_agent/core/edit_engine.py) | A proposal has no authority to write. Recheck the selected targets at apply. |
| Quantities | [Comparison](../src/cad_dxf_agent/core/takeoff_comparison.py), [review](../src/cad_dxf_agent/core/takeoff_review.py) and [PDF measurement](../src/cad_dxf_agent/core/pdf_measure.py) | Retain measurement version, physical units and reviewed calibration. |
| Review delivery | [Revision notes](../src/cad_dxf_agent/core/revision_notes.py) and [browser API](../web/backend/main.py) | A note and a native revision row are separate outputs. |

The offline CLI and single-user [local workstation](../README.md#run-the-browser-app-locally)
need no domain or Firebase credentials. The browser stores local library state in SQLite.
[Team hosting](../README.md#host-the-browser-app-for-a-team) has a separate authentication
and storage boundary. Keep workstation data out of hosted services unless the operator
explicitly chooses a transfer.

## Proposed shared result, version 1

The Python service owns measurement and validation. CLI, browser, desktop and local MCP
adapters call typed operations and translate errors for their audience. No adapter
parses console output or implements a second geometry engine. Keep optional binaries
in resource-limited workers. An unavailable worker returns an explicit capability result.

| Field | Required meaning |
| --- | --- |
| `schema_version`, `operation`, `policy` | Format version, operation name and reproducible policy ID, version and tolerance |
| `sources[]` | SHA-256 of original bytes plus DXF layout, handle and ordered instance path, PDF page, crop, rotation and calibration ID, or IFC model identity and GlobalId |
| `transform`, `units`, `scope` | Source and target frames, ordered placement, unit scale, physical dimension, selected layouts, levels and exclusions |
| `coverage` | Eligible, evaluated and unresolved counts with source-specific reasons |
| `status`, `value`, `reason` | Complete, partial, review, unavailable or rejected. A missing measurement has a null value. Zero requires a measurement. |
| `evidence[]`, `warnings[]`, `confidence` | Source-linked observations, their limitations and the method behind any confidence score |
| `artifacts[]` | Role, media type, relative member name, digest and producing version for each output |

For example, two placements of one pipe can share a byte digest and entity handle.
The ordered insert handles distinguish them. If the second transform is unknown,
return one evaluated placement, one unresolved placement and a partial result.
Withhold the complete drawing total. Never infer a missing unit from viewport size.

## Apply and recovery

Resolve immutable sources and validate schema and units before execution. Present
affected instances, dependent dimensions and proposed fields for review. Bind approval
to the source digests, operation set and destination. Revalidate immediately before
writing a fresh candidate. Reopen the candidate and compare approved and unaffected
geometry. Publish once after verification. A failed write or stale approval leaves the
last verified copy available and records the failing operation.

The packet reader verifies every member and rejects duplicate names, modified content,
wrong originals and unknown schemas. Replay historical packets with their original
measurement rules. Verify normalized content when archive timestamps vary. A new
serializer needs an explicit version and compatibility tests before any default changes.
These contracts belong to `7y4.1`, `7y4.2` and `7y4.3`.
