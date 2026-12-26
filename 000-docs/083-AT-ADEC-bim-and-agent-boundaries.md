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

### Local client trial

The read-only interface in 7xr.1 and 7xr.2 uses Python MCP SDK 1.30.0 and
protocol 2025-11-25. The reference client uses the same Python SDK. The
independent host uses `@modelcontextprotocol/sdk` 1.32.3 on Node 22. Both
launch [the installed server](../README.md#inspect-selected-drawings-from-an-mcp-client)
over stdio. Use `ClientSession` with `stdio_client` in Python or `Client` with
`StdioClientTransport` in TypeScript.

For the office pair, resolve each ID by filename and compare the full returned
JSON with `cad-analyze compare-takeoff issued.dxf addendum.dxf --unit ft --json`.
Check the report digest using the exact page strings. In a second workspace
try the calibrated slab and the registered pipe comment. Request handle 3F
and verify the refusal still names the protected survey layer. Inspect the
input bytes again after cancellation. Keep only the public synthetic examples
in shared evidence. Host grants and IFC tools remain separate decisions.

To reproduce the independent office check from a Linux checkout with the
MCP extra installed, use a temporary directory for the client dependencies.

```bash
trial=$(mktemp -d)
cp -f scripts/verify_mcp_office.mjs "$trial/"
npm install --prefix "$trial" --ignore-scripts @modelcontextprotocol/sdk@1.32.3
node "$trial/verify_mcp_office.mjs" "$(command -v cad-mcp)" src/cad_dxf_agent/examples/office
```

Expect PARTITIONS 20 ft on 43 and OUTLET 1 ea on 44. The client also checks
the report digest, unchanged source bytes and rejection of an output argument.

### Host confirmation trial

Decision 7xr.3 adds [one optional host-selected destination](../README.md#save-one-reviewed-file-from-an-mcp-host).
The default session retains its read-only contract. A tool argument cannot
supply an approval. The trusted MCP client collects a fresh form response.
An automated response is appropriate only in the fixture harness below.

Use the Node environment from the local client trial, the installed MCP,
convert and draw extras, and the project development test environment.

```bash
python -m pytest -k mcp --no-cov
cp -f scripts/verify_mcp_exports.mjs "$trial/"
node "$trial/verify_mcp_exports.mjs" "$(command -v cad-mcp)"
```

The Node harness pins four synthetic inputs by digest. It prints two receipts
and a temporary directory. From that directory run
`cad-analyze review-takeoff review.zip` and check the four pending rows.
Reopen `review.dxf`. Handle 3E runs from (419, 1481) to (447, 1523).
Survey 3F retains its original endpoints and locked layer. Both clients
cancel a request and replay a completed save without a second write.
