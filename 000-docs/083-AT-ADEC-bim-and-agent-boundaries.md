# BIM and agent boundaries

**Proposed decision for review.** The reader, issue exchange and client versions below
need qualification. This record does not add a dependency or enable remote execution.

## R1 · Preserve each model and prove the conflict

Start with an optional IfcOpenShell geometry tree for the first IFC4 experiment
(`cad-dxf-agent-f29.1`). Compare IfcClash against the same two tiny discipline models.
Prefer the tree if it exposes the transforms, unsupported solids and measurement
evidence needed to review one candidate pair. Choose the higher-level backend if it
preserves those observations with lower integration and maintenance cost. A DXF
projection loses the independent solid and placement evidence required for this test.

Record wheel availability by supported OS and Python version, redistribution review,
startup and parse time, peak memory, hard resource limits and malformed-input behavior.
Keep the base CLI usable with the extra removed. Resolve placement and units before
matching objects. A box overlap only nominates a pair. Report penetration, clearance,
touch, containment, openings and unavailable geometry independently. Withhold the
decision for unrelated origins or unreviewed transforms.

Target BCF XML 2.1 for the first viewer trial. Keep stable topic identity under reversed
model order by canonicalizing both model and object identities. Retain the measured
location, policy, selected components and viewpoint. Require schema validation and a
second viewer to select the correct pair at the expected location. Record the viewer
and version. Revisit the exchange version if the recipient cannot reproduce the issue.
Disable export on failure and retain the internal evidence and both originals.

## R2 · Keep authorization in the host

Prefer the Python MCP SDK over a hand-built protocol loop. Select the exact SDK and
protocol pair from a clean two-client compatibility trial under `cad-dxf-agent-7xr.1`.
Record the chosen versions before shipping. Start with local standard input and output.
Reserve stdout for the protocol. Send scrubbed diagnostics to stderr. Defer a network
listener until tenant isolation, authentication and revocation have independent tests.

Expose a capability list, read-only analysis and bounded comparison first. Resolve
opaque IDs within the authorized workspace. Cap result size, page length and runtime.
Reject stale references and paths escaping the workspace. A model response cannot
grant access. The host confirms the proposed operations, destination and expiry.
On replay, return the verified receipt or reject a mismatched request. Never overwrite
an existing file. Test expiry, cancellation, protected layers and source replacement.

Promote each adapter only after both clients agree with the CLI on values and refusal
reasons. On regression disable the affected tool and keep the CLI reader available.
See the [evidence protocol](084-TQ-TEST-evidence-and-model-evaluation.md).
