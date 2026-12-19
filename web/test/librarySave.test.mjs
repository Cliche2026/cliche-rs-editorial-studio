// PR 35, fifth review: the photo test shows all three save outcomes, and "unknown" never says "nothing written".
import { test } from "node:test";
import assert from "node:assert/strict";
import { librarySaveText } from "../src/librarySave.ts";

test("saved, certainly not saved and unknown are three different messages", () => {
  assert.equal(librarySaveText({ save_state: "sacuvano", saved: true }).tone, "ok");
  const no = librarySaveText({ save_state: "nije_sacuvano", saved: false, error: "baza" });
  assert.equal(no.tone, "err");
  assert.match(no.text, /nije uspeo/);
  const unk = librarySaveText({ save_state: "nepoznato", saved: null, error: "ishod nije poznat" });
  assert.equal(unk.tone, "warn");
  assert.match(unk.text, /nije poznat/);
  assert.doesNotMatch(unk.text, /ništa .* nije upisano|nije uspeo/);
});

test("an older report without save_state still reads its saved value", () => {
  assert.equal(librarySaveText({ saved: null }).tone, "warn");
  assert.equal(librarySaveText({ saved: false }).tone, "err");
});
