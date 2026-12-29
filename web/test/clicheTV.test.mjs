import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
const page = readFileSync(new URL("../src/pages/ClicheTV.tsx", import.meta.url), "utf8");
const main = readFileSync(new URL("../src/main.tsx", import.meta.url), "utf8");
test("TV pilot is in the authenticated Studio shell", () => {
  assert.match(main, /<Route path="\/tv" element=\{<ClicheTV \/>\}/);
  assert.match(page, /user.role !== "owner" && user.role !== "admin"/);
});
test("pilot does not call backend or publishing endpoints", () => {
  assert.doesNotMatch(page, /\b(fetch|post|patch|put|api)\s*\(/);
  assert.doesNotMatch(page, /autoPlay|<iframe/);
  assert.match(page, /localService/);
  assert.match(page, /URL.revokeObjectURL/);
});
