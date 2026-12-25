import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";

test("legal pages are standalone public HTML, not authenticated React routes", () => {
  for (const [file, title] of [["terms.html", "Terms of Service"], ["privacy.html", "Privacy Policy"]]) {
    const html = readFileSync(new URL("../public/" + file, import.meta.url), "utf8");
    const doc = new JSDOM(html).window.document;
    assert.equal(doc.querySelector("h1").textContent, title);
    assert.equal(doc.querySelectorAll("script").length, 0);
    assert.ok(doc.querySelector('a[href="mailto:info@cliche.rs"]'));
    assert.ok(doc.querySelector('a[href="/terms.html"]'));
    assert.ok(doc.querySelector('a[href="/privacy.html"]'));
  }
  const login = readFileSync(new URL("../src/pages/Login.tsx", import.meta.url), "utf8");
  assert.match(login, /href="\/terms\.html"/);
  assert.match(login, /href="\/privacy\.html"/);
});
