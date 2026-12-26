// Synthetic fixtures only. Real host confirmation must be an independent human action.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { tmpdir } from "node:os";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { ElicitRequestSchema } from "@modelcontextprotocol/sdk/types.js";

const [command] = process.argv.slice(2);
assert(command, "Run from the checkout with the installed cad-mcp executable");
const workspace = mkdtempSync(join(tmpdir(), "cad-export-"));
const digest = (bytes) => createHash("sha256").update(bytes).digest("hex");
const fixtures = {
  "issued.dxf": "cc75398d5387ae9801c107f680de68209973bcb6898691e1bdaa2892c2efc599",
  "addendum.dxf": "64a8cab32731199c0ce0f71ead670166a5185265490bfe91641f7415345f780f",
  "piping.dxf": "1b21bca1f3d468f1865477febe60ac2101f376bbbd12338b77b0bbc96c61dd41",
  "piping.pdf": "71f3561762347d7a596af35850c66322d443954a63a4a8dc30264cff3633e352",
};
for (const [name, expected] of Object.entries(fixtures)) {
  const dir = name.startsWith("piping")
    ? "tests/fixtures/revision/footprint"
    : "src/cad_dxf_agent/examples/office";
  const bytes = readFileSync(join(dir, name));
  assert.equal(digest(bytes), expected);
  writeFileSync(join(workspace, name), bytes, { flag: "wx" });
}

for (const kind of ["dxf", "zip"]) {
  const output = join(workspace, "review." + kind);
  const client = new Client(
    { name: "synthetic-export-test", version: "1" },
    { capabilities: { elicitation: { form: {} } } },
  );
  let report;
  let prompts = 0;
  client.setRequestHandler(ElicitRequestSchema, ({ params }) => {
    assert.equal(params.mode, "form");
    assert(params.message.includes(JSON.stringify(output)));
    assert(params.message.includes(report.artifact.sha256));
    for (const source of report.sources) assert(params.message.includes(source.sha256));
    if (++prompts === 1) return { action: "cancel" };
    const code = params.message.match(/enter ([A-F0-9]{6})/)[1];
    return { action: "accept", content: { confirmation: code } };
  });
  const call = async (name, args = {}, rejected = false) => {
    const reply = await client.callTool({ name, arguments: args });
    assert.equal(Boolean(reply.isError), rejected, reply.content[0].text);
    assert.deepEqual(JSON.parse(reply.content[0].text), reply.structuredContent);
    return reply.structuredContent;
  };
  try {
    await client.connect(new StdioClientTransport({
      command: resolve(command),
      args: ["--workspace", workspace, "--save-as", output, ...Object.keys(fixtures)],
    }));
    const { tools } = await client.listTools();
    assert.deepEqual(tools.filter(t => !t.annotations.readOnlyHint).map(t => t.name), ["save_as"]);
    const { sources } = await call("list_sources");
    const ids = Object.fromEntries(sources.map(s => [s.filename, s.source_id]));
    if (kind === "dxf") {
      const args = { pdf: ids["piping.pdf"], drawing: ids["piping.dxf"], page: 1, slot: 1 };
      const locked = await call("review_redline", { ...args, registered_handle: "3F" });
      assert.equal(locked.status, "review");
      await call("save_as", { report_id: locked.artifact.report_id }, true);
      report = await call("review_redline", { ...args, registered_handle: "3E" });
      assert.equal(report.value.operation.target_handle, "3E");
    } else {
      report = await call("compare_takeoff", {
        before: ids["issued.dxf"], after: ids["addendum.dxf"], unit: "ft",
      });
      assert.equal(report.value.rows.length, 4);
    }
    const args = { report_id: report.artifact.report_id };
    await call("save_as", { ...args, approve: true }, true);
    assert.equal(prompts, 0);
    await call("save_as", args, true);
    assert(!existsSync(output));
    const receipt = await call("save_as", args);
    assert.equal(receipt.value.report_sha256, report.artifact.sha256);
    assert.equal(receipt.value.sha256, digest(readFileSync(output)));
    const stamp = statSync(output).mtimeMs;
    assert.deepEqual(await call("save_as", args), receipt);
    assert.equal(statSync(output).mtimeMs, stamp);
    assert.equal(prompts, 2);
    console.log(JSON.stringify(receipt.value));
  } finally {
    await client.close();
  }
}
for (const [name, expected] of Object.entries(fixtures)) {
  assert.equal(digest(readFileSync(join(workspace, name))), expected);
}
console.log(workspace);
