// Regression test for review finding N01: markdown is sanitized before it reaches the DOM.
// Run: npm test  (node --test, jsdom provides the DOM DOMPurify needs)
import { test } from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import createDOMPurify from "dompurify";
import { makeMarkdownRenderer } from "../src/markdown.ts";

const { window } = new JSDOM("");
const render = makeMarkdownRenderer(createDOMPurify(window));

function mount(html) {
  const doc = new JSDOM(`<div id="r">${html}</div>`, { runScripts: "outside-only" });
  return doc.window.document.getElementById("r");
}

test("onerror/onload and script are removed (current and historical version use the same renderer)", () => {
  const md = 'Uvod\n\n<img src="x" onerror="window.__pwned=1">\n\n<svg onload="alert(1)"></svg><script>window.__pwned=2</script>\n\n<p onclick="x()">klik</p>';
  const html = render(md);
  assert.doesNotMatch(html, /onerror|onload|onclick|<script|<svg/i);
  const root = mount(html);
  for (const el of root.querySelectorAll("*")) for (const a of el.attributes) assert.ok(!a.name.startsWith("on"), a.name);
});

test("javascript:, data: and vbscript: links are dropped, safe links kept and hardened", () => {
  const html = render("[a](javascript:alert(1)) [b](JaVaScRiPt:alert(1)) [c](data:text/html,<script>1</script>) [d](vbscript:x) [e](https://cliche.rs/moda/) [f](/interni) [g](mailto:info@cliche.rs)");
  const links = [...mount(html).querySelectorAll("a")];
  const hrefs = links.map((a) => a.getAttribute("href")).filter(Boolean);
  assert.deepEqual(hrefs, ["https://cliche.rs/moda/", "/interni", "mailto:info@cliche.rs"]);
  for (const a of links.filter((l) => l.getAttribute("href"))) assert.equal(a.getAttribute("rel"), "noopener noreferrer nofollow");
  const raw = render('<a href="javascript:alert(1)">x</a><iframe src="https://evil"></iframe><form action="/x"><input></form>');
  assert.doesNotMatch(raw, /javascript:|<iframe|<form|<input/i);
});

test("ordinary markdown still renders: headings, lists, tables, emphasis, links", () => {
  const md = "# Naslov\n\n## Podnaslov\n\nTekst sa **bold** i *italik*.\n\n- jedan\n- dva\n\n1. prvi\n2. drugi\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n> citat\n\n[Cliché](https://cliche.rs)";
  const root = mount(render(md));
  assert.equal(root.querySelector("h1").textContent, "Naslov");
  assert.equal(root.querySelector("h2").textContent, "Podnaslov");
  assert.equal(root.querySelectorAll("ul li").length, 2);
  assert.equal(root.querySelectorAll("ol li").length, 2);
  assert.equal(root.querySelectorAll("table td").length, 2);
  assert.ok(root.querySelector("strong") && root.querySelector("em") && root.querySelector("blockquote"));
  assert.equal(root.querySelector("a").getAttribute("href"), "https://cliche.rs");
});

test("empty / null body renders empty", () => {
  assert.equal(render(null), "");
  assert.equal(render(""), "");
});
