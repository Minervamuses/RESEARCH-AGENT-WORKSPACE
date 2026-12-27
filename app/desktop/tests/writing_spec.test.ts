import assert from "node:assert/strict";
import test from "node:test";

import type { WritingSpecDto } from "../src/protocol.ts";
import { writingForSubmission } from "../src/lib/writing.ts";

const path = "/project/a/notes.md";
const version = "1".repeat(64);
const saved: WritingSpecDto = { path, status: "saved", text: "每節先講結論🙂\n", enabled: true, version };

test("a turn carries only the author's saved and enabled requirements", () => {
  assert.deepEqual(writingForSubmission(saved), { path, version, text: "每節先講結論🙂\n" });
  const omitted: (WritingSpecDto | null)[] = [
    null,
    { path, status: "none", text: null, enabled: null, version: null },
    { ...saved, enabled: false },
    { ...saved, status: "changed", issue: "Changed outside Writing." },
    { path, status: "damaged", text: null, enabled: null, version, issue: "Damaged." },
  ];
  for (const spec of omitted) assert.equal(writingForSubmission(spec), undefined);
});
