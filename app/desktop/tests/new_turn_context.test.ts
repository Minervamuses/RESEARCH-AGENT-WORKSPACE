import assert from "node:assert/strict";
import test from "node:test";

import { newTurnContext } from "../src/lib/composer.ts";
import type { DocumentContextDto, ProjectWorkspaceDto, SessionCreatedDto } from "../src/protocol.ts";

const project: ProjectWorkspaceDto = {
  rootPath: "/project", projectId: "p1", historyDirectory: "/history", rulesText: "old rules", rulesFingerprint: "0".repeat(64),
  researchFingerprint: null, status: "opened",
};
const inspected: ProjectWorkspaceDto = { ...project, status: "ready", rulesText: "rules now", rulesFingerprint: "1".repeat(64) };
const session = { permissionMode: "ask", thinkingMode: "extended", loadedSkills: ["grill"] } as unknown as SessionCreatedDto;
const document: DocumentContextDto = {
  rootPath: "/project", path: "/project/a.md", editorRevision: 3, sourceText: "text", diskFingerprint: "2".repeat(64), rangeStartUtf16: 0, rangeEndUtf16: 2,
};
const input = {
  project, inspected, session, draft: "check @grill", selectedSkills: new Set(["grill"]), document: null,
  writingSpec: undefined, writingAction: undefined, references: [],
};

test("a turn carries the rules as they are now and only what applies to it", () => {
  assert.deepEqual(newTurnContext(input), {
    projectId: "p1", rootPath: "/project", permissionMode: "ask", requestedThinkingMode: "extended",
    skillReferences: [{ name: "grill", startUtf16: 6, endUtf16: 12 }],
    projectRules: { text: "rules now", fingerprint: "1".repeat(64) }, references: [],
  });
  const { rangeStartUtf16: _start, rangeEndUtf16: _end, ...background } = document;
  const writingSpec = { path: document.path, version: "3".repeat(64), text: "short" };
  const full = newTurnContext({ ...input, document, writingSpec, writingAction: { kind: "propose" } });
  assert.deepEqual([full.documentContext, full.writingSpec, full.writingAction], [background, writingSpec, { kind: "propose" }]);
});

test("nothing is sent into a project whose history moved", () => {
  for (const change of [{ historyDirectory: "/elsewhere" }, { projectId: "p2" }, { status: "needs_configuration" as const }]) {
    assert.throws(() => newTurnContext({ ...input, inspected: { ...inspected, ...change } }), /history configuration changed/);
  }
});
