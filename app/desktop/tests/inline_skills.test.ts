import assert from "node:assert/strict";
import test from "node:test";
import * as h from "../src/lib/composer.ts";

test("middle and cursor-back Skill insertion replaces only the current token", () => {
  const text = "請先@resea 再找引用，保留後文";
  const cursor = text.indexOf(" 再");
  const token = h.inlineSkillToken(text, cursor, cursor)!;
  assert.equal(token.prefix, "resea");
  const inserted = h.insertInlineSkill(text, token, "research-writting");
  assert.equal(inserted.text, "請先@research-writting 再找引用，保留後文");
  assert.equal(inserted.caret, "請先@research-writting".length);
  const mid = "先 @research-writ 後";
  const back = mid.indexOf("search");
  const replacement = h.insertInlineSkill(mid, h.inlineSkillToken(mid, back, back)!, "citation");
  assert.equal(replacement.text, "先 @citation 後");
});

test("references keep original UTF16 order and duplicate positions after editing", () => {
  const text = "😀先@research-writting，再 @citation 後 @citation";
  const refs = h.inlineSkillReferences(text, ["research-writting", "citation"]);
  assert.deepEqual(refs.map((r) => r.name), ["research-writting", "citation", "citation"]);
  for (const ref of refs) assert.equal(text.slice(ref.startUtf16, ref.endUtf16), "@" + ref.name);
  const edited = "前文 " + text;
  const moved = h.inlineSkillReferences(edited, ["research-writting", "citation"]);
  assert.equal(moved[0].startUtf16, refs[0].startUtf16 + 3);
});

test("email, domain, ordinary at-text and stale picker choices are explicit", () => {
  const text = "a@citation.org @citation.org @ordinary @ text";
  assert.deepEqual(h.inlineSkillReferences(text, ["citation"]), []);
  assert.equal(h.inlineSkillToken("a@cit", 5, 5), null);
  assert.equal(h.inlineSkillToken("@citation.org", 9, 9), null);
  assert.throws(() => h.inlineSkillReferences("@removed", [], new Set(["removed"])), /no longer available/);
});

test("menu Enter selects once, IME and Shift+Enter do not submit, and Esc closes", () => {
  const events: string[] = [];
  const actions = { select: () => events.push("select"), move: () => events.push("move"), close: () => events.push("close"), submit: () => events.push("submit") };
  const key = (name: string, shift = false, composing = false) => h.handleComposerKey({ key: name, shiftKey: shift, isComposing: composing, preventDefault: () => {} }, { open: true, count: 2, active: 0 }, actions);
  key("Enter"); key("Enter", false, true); key("Enter", true); key("ArrowDown"); key("Escape");
  assert.deepEqual(events, ["select", "move", "close"]);
});
