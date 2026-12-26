// Independent stdio smoke test for the synthetic office pair. See decision 083.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const [command, workspace] = process.argv.slice(2);
assert(command && workspace, "Supply the cad-mcp executable and office directory");
const names = ["issued.dxf", "addendum.dxf"];
const digest = (data) => createHash("sha256").update(data).digest("hex");
const hashes = () => names.map((name) => digest(readFileSync(join(workspace, name))));
const original = hashes();
const client = new Client({ name: "office-review", version: "1" });
const transport = new StdioClientTransport({
  command: resolve(command),
  args: ["--workspace", resolve(workspace), ...names],
});

async function call(name, args = {}) {
  const result = await client.callTool({ name, arguments: args });
  assert(!result.isError, result.content[0].text);
  assert.deepEqual(JSON.parse(result.content[0].text), result.structuredContent);
  return result.structuredContent;
}

try {
  await client.connect(transport);
  const { tools } = await client.listTools();
  assert(tools.every((tool) => tool.annotations?.readOnlyHint && tool.outputSchema));
  const { value } = await call("capabilities");
  assert.equal(value.protocol, "2025-11-25");
  assert(value.read_only);
  const { sources } = await call("list_sources");
  assert.deepEqual(sources.map((s) => s.filename), names);
  assert.deepEqual(sources.map((s) => s.sha256), original);
  const [before, after] = sources.map((s) => s.source_id);
  const { artifact } = await call("compare_takeoff", { before, after, unit: "ft" });
  let report = "";
  for (let page = 0; page < artifact.pages; page++) {
    const part = await call("read_report", { report_id: artifact.report_id, page });
    report += part.chunk;
  }
  assert.equal(digest(report), artifact.sha256);
  const { rows } = JSON.parse(report);
  for (const [scope, delta, unit, handle] of [
    ["PARTITIONS", 20, "ft", "43"],
    ["OUTLET", 1, "ea", "44"],
  ]) {
    const row = rows.find((r) => r.scope === scope);
    assert.equal(row.delta, delta);
    assert.equal(row.unit, unit);
    assert(row.after_items.some((item) => item.entity_handles.includes(handle)));
    console.log(scope, delta, unit, handle);
  }
  const denied = await client.callTool({
    name: "analyze", arguments: { drawing: before, output: "copy.dxf" },
  });
  assert(denied.isError);
} finally {
  await client.close();
  assert.deepEqual(hashes(), original);
}
