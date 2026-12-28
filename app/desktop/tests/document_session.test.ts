import assert from "node:assert/strict";
import test from "node:test";

import { BackendClientError } from "../src/backend.ts";
import { createDocumentSession, documentIsDirty, type DocumentSession } from "../src/lib/documentSession.ts";
import type { DocumentContextDto, DocumentCreateDto, DocumentResultDto, MethodParams, SubmittedContext } from "../src/protocol.ts";

const ROOT = "/project", A = "/project/a.md", B = "/project/b.md";
const TURN = "123e4567e89b42d3a456426614174000";
const print = (text: string) => [...new TextEncoder().encode(text)].map((byte) => byte.toString(16).padStart(2, "0")).join("").padStart(64, "0").slice(-64);
const refused = (message: string) => new BackendClientError({ code: "DOCUMENT_ERROR", message, retryable: false, source: "business" });

/** The files on disk. An agent edit puts "AGENT " before the text; undo removes it. */
class Backend {
  disk = new Map([[A, "alpha\n"], [B, "bee\n"]]);
  sent: string[] = [];
  applied: MethodParams["document.apply"][] = [];
  answer: "saved" | "cancelled" = "saved";
  failNext: string | null = null;
  gate: Promise<void> | null = null;
  requests: [string, boolean][] = [];

  private async wait(what: string) {
    this.sent.push(what);
    await this.gate;
    const failure = this.failNext;
    this.failNext = null;
    if (failure !== null) throw refused(failure);
  }
  private write(context: DocumentContextDto, text: string, revision: number): DocumentResultDto {
    const disk = this.disk.get(context.path)!, same = { path: context.path, rootPath: ROOT };
    if (print(disk) !== context.diskFingerprint) {
      return { ...same, status: "conflict", currentDiskText: disk, candidateText: text, expectedSnapshot: { ...context, diskFingerprint: print(disk) } };
    }
    this.disk.set(context.path, text);
    return { ...same, status: "saved", sourceText: text, diskFingerprint: print(text), editorRevision: revision, rangeStartUtf16: 0, rangeEndUtf16: text.length };
  }
  documentOpen = async ({ path }: { path: string }) => {
    await this.wait(`open ${path}`);
    const sourceText = this.disk.get(path)!;
    return { rootPath: ROOT, path, sourceText, diskFingerprint: print(sourceText), editorRevision: 0 };
  };
  documentSave = async ({ documentContext }: MethodParams["document.save"]) => {
    await this.wait(`save ${documentContext.path}`);
    return this.write(documentContext, documentContext.sourceText, documentContext.editorRevision);
  };
  documentApplyTracked = (params: MethodParams["document.apply"]) => {
    this.applied.push(params);
    const { documentContext, undoOfCallId, expectedSnapshot } = params;
    const result = async (): Promise<DocumentResultDto> => {
      await this.wait(undoOfCallId === undefined ? "apply" : "undo");
      if (this.answer === "cancelled") return { path: documentContext.path, status: "cancelled" };
      const text = undoOfCallId === undefined ? `AGENT ${documentContext.sourceText}` : documentContext.sourceText.replace("AGENT ", "");
      return this.write(expectedSnapshot ?? documentContext, text, documentContext.editorRevision + 1);
    };
    return { requestId: `apply-${this.applied.length}`, result: result() };
  };
  documentCreateTracked = (params: MethodParams["document.create"]) => ({
    requestId: "create-1",
    result: this.wait("create").then((): DocumentCreateDto => {
      const path = `${ROOT}/${params.path}`;
      this.disk.set(path, params.text);
      return { document: { rootPath: ROOT, path, sourceText: params.text, editorRevision: 0, diskFingerprint: print(params.text) }, issue: "no record" };
    }),
  });
}

function setup() {
  const backend = new Backend();
  const state = { ready: true, shown: 0 };
  const session = createDocumentSession(backend, {
    ready: () => state.ready, onShow: () => { state.shown += 1; },
    onRequest: (requestId, running) => { backend.requests.push([requestId, running]); },
  });
  const type = (text: string) => {
    const { document } = session.getState();
    session.edit({ ...document!, sourceText: text, editorRevision: document!.editorRevision + 1 });
  };
  return { backend, session, state, type };
}
const open = (session: DocumentSession, path = A) => session.open(ROOT, async () => path, () => true);
const context = (session: DocumentSession): SubmittedContext => ({
  projectId: "p1", rootPath: ROOT, permissionMode: "ask", requestedThinkingMode: "normal", skillReferences: [], references: [],
  projectRules: { text: "", fingerprint: "0".repeat(64) }, documentContext: session.getState().document!,
});
const edit = (callId: string) => ({ turnId: TURN, callId, parentRequestId: "turn-request" });
function hold(backend: Backend) {
  let release = () => {};
  backend.gate = new Promise((resolve) => { release = () => { backend.gate = null; resolve(); }; });
  return release;
}

test("a file is opened unless the author picks none or stays", async () => {
  const { backend, session, state } = setup();
  assert.equal(await session.open(ROOT, async () => null, () => true), false);
  assert.equal(await session.open(ROOT, async () => A, () => false), false);
  assert.deepEqual(backend.sent, []);
  assert.equal(await open(session), true);
  assert.equal(session.getState().document?.sourceText, "alpha\n");
  assert.equal(documentIsDirty(session.getState()), false);
  assert.equal(await session.open("/elsewhere", async () => B, () => true), false);
  assert.match(session.getState().notice!, /different project/);
  assert.equal(session.getState().document?.path, A);
  await open(session);
  assert.equal(session.getState().loadId, 2, "the same file opened again starts a new editor");
  assert.deepEqual([state.shown, session.getState().notice, session.getState().busy], [2, null, false]);
});

test("saving keeps what was typed meanwhile", async () => {
  const { backend, session, type } = setup();
  await open(session);
  type("mine\n");
  assert.equal(await session.save(), true);
  assert.equal(backend.disk.get(A), "mine\n");
  const release = hold(backend);
  type("mine too\n");
  const saving = session.save();
  assert.equal(session.getState().busy, true);
  assert.equal(await session.save(), false, "one operation at a time");
  type("mine too, and more\n");
  release();
  assert.equal(await saving, false);
  assert.equal(session.getState().document?.sourceText, "mine too, and more\n");
  assert.equal(documentIsDirty(session.getState()), true);
  backend.failNext = "Disk full.";
  assert.equal(await session.save(), false);
  assert.equal(session.getState().notice, "Disk full. Your editor text is retained.");
});

test("nothing is sent while the backend cannot take it", async () => {
  const { backend, session, state, type } = setup();
  await open(session);
  type("mine\n");
  state.ready = false;
  assert.equal(await session.save(), false);
  await session.apply({ turnId: TURN, callId: "e1" });
  assert.deepEqual(backend.sent, [`open ${A}`]);
});

test("a file changed outside is overwritten only on request", async () => {
  const { backend, session, type } = setup();
  await open(session);
  type("mine\n");
  backend.disk.set(A, "theirs\n");
  assert.equal(await session.save(), false);
  assert.equal(session.getState().conflict?.result.currentDiskText, "theirs\n");
  await session.resolveConflict("cancel");
  assert.deepEqual([session.getState().conflict, session.getState().notice, backend.disk.get(A)], [null, null, "theirs\n"]);
  await session.save();
  await session.resolveConflict("use");
  assert.deepEqual([session.getState().conflict, backend.disk.get(A), documentIsDirty(session.getState())], [null, "mine\n", false]);
});

test("a turn's edits follow each other and the last one can be undone", async () => {
  const { backend, session, type } = setup();
  await open(session);
  session.beginTurn(context(session));
  const release = hold(backend);
  const first = session.propose(edit("e1"), () => true), second = session.propose(edit("e2"), () => true);
  await Promise.resolve();
  assert.deepEqual(backend.requests, [["apply-1", true]], "the second waits for the first");
  assert.equal(session.approvalContext(TURN)?.sourceText, "alpha\n");
  release();
  await Promise.all([first, second]);
  assert.equal(backend.disk.get(A), "AGENT AGENT alpha\n");
  assert.deepEqual(backend.requests, [["apply-1", true], ["apply-1", false], ["apply-2", true], ["apply-2", false]]);
  assert.equal(session.getState().lastAction?.callId, "e2");
  session.endTurn();
  await session.undo();
  assert.equal(backend.applied.at(-1)?.undoOfCallId, "e2");
  assert.equal(session.getState().document?.sourceText, "AGENT alpha\n");
  assert.equal(session.getState().lastAction, null);
  type("typed\n");
  backend.answer = "cancelled";
  await session.apply({ turnId: TURN, callId: "e3" });
  assert.equal(session.getState().document?.sourceText, "typed\n", "a denied edit leaves the text alone");
});

test("an edit proposed during a save waits for it; one from a stopped turn is dropped", async () => {
  const { backend, session } = setup();
  await open(session);
  session.beginTurn(context(session));
  const release = hold(backend);
  const saving = session.save(), proposed = session.propose(edit("e1"), () => true), stopped = session.propose(edit("e2"), () => false);
  release();
  await Promise.all([saving, proposed, stopped]);
  assert.deepEqual(backend.sent, [`open ${A}`, `save ${A}`, "apply"]);
  assert.equal(backend.disk.get(A), "AGENT alpha\n");
  await session.propose({ ...edit("e3"), referenceId: "unknown" }, () => true);
  assert.equal(backend.applied.length, 1);
  assert.ok(session.getState().notice);
});

test("an edit over a changed file asks, and the choice is sent with the text it was made for", async () => {
  const { backend, session } = setup();
  await open(session);
  session.beginTurn(context(session));
  backend.disk.set(A, "theirs\n");
  await session.propose(edit("e1"), () => true);
  assert.equal(session.getState().conflict?.action?.callId, "e1");
  await session.resolveConflict("use");
  assert.equal(backend.applied.at(-1)?.resolution, "use");
  assert.equal(backend.applied.at(-1)?.expectedSnapshot?.diskFingerprint, print("theirs\n"));
  assert.deepEqual([backend.disk.get(A), session.getState().conflict], ["AGENT alpha\n", null]);
});

test("a conflict can be left after its turn was stopped", async () => {
  for (const choice of ["keep", "cancel"] as const) {
    const { backend, session, state } = setup();
    await open(session);
    session.beginTurn(context(session));
    backend.disk.set(A, "theirs\n");
    await session.propose(edit("e1"), () => true);
    backend.failNext = "The owning turn was stopped";
    await session.resolveConflict("use");
    assert.ok(session.getState().conflict);
    state.ready = false;
    await session.resolveConflict(choice);
    assert.deepEqual([session.getState().conflict, session.getState().notice, backend.disk.get(A)], [null, null, "theirs\n"]);
  }
});

test("a created file is shown unless the author went on writing", async () => {
  const { backend, session, type } = setup();
  const attempt = { operationId: TURN, path: "new.md", text: "new\n" };
  assert.deepEqual(await session.create(attempt, ROOT, () => true), { path: "/project/new.md", opened: true, issue: "no record" });
  assert.equal(session.getState().document?.sourceText, "new\n");
  await open(session);
  const release = hold(backend);
  const creating = session.create(attempt, ROOT, () => true);
  type("typed while the approval was open\n");
  release();
  assert.equal((await creating)?.opened, false);
  assert.equal(session.getState().document?.path, A);
  backend.failNext = "The file exists.";
  await assert.rejects(session.create(attempt, ROOT, () => true), /The file exists/);
  assert.equal(session.getState().busy, false);
});

test("a restart ends the operation and its late answer is dropped", async () => {
  const { backend, session, type } = setup();
  await open(session);
  type("mine\n");
  const release = hold(backend);
  const saving = session.save();
  session.interrupt();
  assert.equal(session.getState().busy, false);
  release();
  assert.equal(await saving, false);
  await session.settled();
  assert.equal(documentIsDirty(session.getState()), true, "the text stays unsaved until a save is confirmed");
  session.close();
  assert.deepEqual([session.getState().document, documentIsDirty(session.getState())], [null, false]);
});
