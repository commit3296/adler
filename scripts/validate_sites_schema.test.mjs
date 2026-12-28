import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { validate } from "./validate_sites_schema.mjs";

// Rust reads the same cases. Keep the fixtures independent of either validator.
const path = new URL("../adler-core/tests/fixtures/registry_metadata.json", import.meta.url);
const { site, cases } = JSON.parse(fs.readFileSync(path, "utf8"));

test("the shared registry cases have unique IDs and cover both outcomes", () => {
  assert.ok(cases.every(({ id }) => typeof id === "string" && id.length > 0));
  assert.equal(new Set(cases.map(({ id }) => id)).size, cases.length);
  assert.deepEqual(new Set(cases.map(({ valid }) => valid)), new Set([true, false]));
});

for (const { id, fields, valid } of cases) {
  test(`registry metadata / ${id}`, () => {
    const accepted = validate({ sites: [{ ...site, ...fields }] });
    assert.equal(accepted, valid, JSON.stringify(validate.errors));
  });
}

test("an overlapping supplement row must pass validation before merging", (t) => {
  const cwd = fs.mkdtempSync(join(os.tmpdir(), "adler-schema-"));
  t.after(() => fs.rmSync(cwd, { recursive: true, force: true }));
  const data = join(cwd, "adler-core", "data");
  fs.mkdirSync(data, { recursive: true });
  const invalid = { ...site, known_present: ["one", " "] };
  fs.writeFileSync(join(data, "sites.json"), JSON.stringify({ sites: [site] }));
  fs.writeFileSync(join(data, "sites_wmn.json"), JSON.stringify({ sites: [invalid] }));
  const script = fileURLToPath(new URL("./validate_sites_schema.mjs", import.meta.url));
  const run = spawnSync(process.execPath, [script], { cwd, encoding: "utf8" });
  assert.equal(run.status, 1, run.stderr);
  assert.match(run.stdout, /sites\.json: schema OK/);
  assert.match(run.stderr, /sites_wmn\.json::\/sites\/0\/known_present\/1:/);
});
