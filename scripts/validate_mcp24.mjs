// Validate the actual discovery schemas and replies from examples/integration/mcp.py.
import assert from "node:assert/strict";
import fs from "node:fs";
import Ajv2020 from "ajv/dist/2020.js";

const { tool, successes, errors } = JSON.parse(fs.readFileSync(0, "utf8"));
const path = new URL("../docs/evidence/v0.24.0/stage01/reference.json", import.meta.url);
const { base, invalid } = JSON.parse(fs.readFileSync(path, "utf8")).examples;
const ajv = new Ajv2020({ strict: false });
// ScanFilter also advertises explicit min/max for validators without this format.
ajv.addFormat("uint32", { type: "number", validate: n => Number.isInteger(n) && n >= 0 && n <= 0xffffffff });
assert.equal(tool.inputSchema.properties.top.maximum, 0xffffffff);
const input = ajv.compile(tool.inputSchema);
const output = ajv.compile(tool.outputSchema);
assert.equal(tool.outputSchema.type, "object");
assert.equal(successes.length, base.length);
assert.equal(errors.length, invalid.length);
for (const { request } of base) assert(input(request), ajv.errorsText(input.errors));
for (const request of invalid) assert(!input(request), JSON.stringify(request));
for (const top of [-1, 0x100000000, 1.2]) assert(!input({ top }));
assert(input({ top: 0xffffffff }));
for (const data of [...successes, ...errors]) assert(output(data), ajv.errorsText(output.errors));

// Guard against an accidentally permissive schema passing every example.
const preview = successes[0];
for (const key of Object.keys(base[0].response)) {
  const copy = { ...preview };
  delete copy[key];
  assert(!output(copy), `accepted missing ${key}`);
}
for (const change of [{ schema_version: 99 }, { listed: -1 }, { listed: true },
                       { state: "unknown" }, { top: "50" }, { catalog: "wrong" }]) {
  assert(!output({ ...preview, ...change }), JSON.stringify(change));
}
assert(output({ ...preview, future_field: true }));
assert(!output({ error: "unknown" }));
