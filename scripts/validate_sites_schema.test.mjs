import assert from "node:assert/strict";
import test from "node:test";
import { validate } from "./validate_sites_schema.mjs";

function valid(fields) {
  return validate({
    sites: [{ name: "Example", url: "https://example.org/{username}", engine: "fixture", ...fields }],
  });
}

test("disabled entries require a meaningful explanation", () => {
  assert.ok(valid({ disabled: true, disabled_reason: "Retired" }));
  for (const reason of [undefined, "", "   "]) {
    assert.equal(valid({ disabled: true, disabled_reason: reason }), false);
  }
});

test("enabled entries cannot carry stale explanations", () => {
  for (const disabled of [undefined, false]) {
    assert.ok(valid({ disabled }));
    assert.equal(valid({ disabled, disabled_reason: "Retired" }), false);
  }
});

test("tags are unique and have no surrounding whitespace", () => {
  assert.ok(valid({ tags: ["a", "source:example"] }));
  for (const tags of [["a", "a"], [""], [" "], [" a"], ["a "]]) {
    assert.equal(valid({ tags }), false);
  }
});
