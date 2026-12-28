import assert from "node:assert/strict";
import test from "node:test";

import { closeQuestion, unsavedWork, type UnsavedState } from "../src/lib/unsaved.ts";
import type { WritingProposal } from "../src/lib/writingProposal.ts";

const clean: UnsavedState = {
  documentPath: "/paper/intro.md", documentDirty: false, requirementsDraft: false, message: "", references: 0, proposal: null,
};
const proposal = (values: Partial<WritingProposal>): WritingProposal => ({
  sessionId: "s", path: null, received: true, stated: [], inferred: [], analysis: null, document: null, text: "", keptText: "", open: true, ...values,
});
const draft = (createdPath: string | null) => ({ text: "# New", createdPath }) as WritingProposal["document"];

test("a window with nothing to lose closes without a question", () => {
  assert.deepEqual(unsavedWork(clean), []);
  assert.deepEqual(unsavedWork({ ...clean, message: "  \n" }), []);
  assert.deepEqual(unsavedWork({ ...clean, proposal: proposal({ text: "kept", keptText: "kept", document: draft("/paper/new.md") }) }), []);
});

test("each kind of unsaved work is named", () => {
  assert.deepEqual(unsavedWork({ ...clean, documentDirty: true }), ["Changes to intro.md"]);
  assert.deepEqual(unsavedWork({ ...clean, requirementsDraft: true }), ["Writing requirements"]);
  assert.deepEqual(unsavedWork({ ...clean, message: "改短" }), ["An unsent message"]);
  assert.deepEqual(unsavedWork({ ...clean, references: 1 }), ["An unsent message"]);
  assert.deepEqual(unsavedWork({ ...clean, proposal: proposal({ document: draft(null) }) }), ["A new document that has not been created"]);
  assert.deepEqual(unsavedWork({ ...clean, proposal: proposal({ text: "my own line" }) }), ["An edited writing proposal"]);
  assert.match(closeQuestion(["Changes to intro.md", "An unsent message"]), /• Changes to intro\.md\n• An unsent message/);
});
