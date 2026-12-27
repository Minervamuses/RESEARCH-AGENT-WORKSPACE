import assert from "node:assert/strict";
import test, { after } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer, type ViteDevServer } from "vite";

import { BackendClientError } from "../src/backend.ts";
import type { SubmittedContext, TranscriptTurnDto, WritingSpecDto } from "../src/protocol.ts";
import {
  INITIAL_WRITING_STATE, MAX_WRITING_BYTES, canAddToWriting, canSaveDraft, draftIsStale, withoutWritingItem, writingForSubmission,
  writingItems, writingSentWith, writingStatusText, type WritingState,
} from "../src/lib/writing.ts";
import { createWritingStore, type WritingApi } from "../src/lib/writingStore.ts";
import { acceptWritingSuggestion, suggestionFromTurn, type WritingSuggestion } from "../src/lib/writingSuggestion.ts";

const A = "/project/a/notes.md", B = "/project/a/other.md";
const version = "1".repeat(64);
const saved: WritingSpecDto = { path: A, status: "saved", text: "每節先講結論🙂\n不要用條列\n", enabled: true, version };
const none = (path: string): WritingSpecDto => ({ path, status: "none", text: null, enabled: null, version: null });

let server: Promise<ViteDevServer> | undefined;
function load<T>(path: string): Promise<T> {
  server ??= createServer({
    configFile: false, root: new URL("..", import.meta.url).pathname,
    server: { middlewareMode: true, hmr: false, ws: false }, appType: "custom",
  });
  return server.then((vite) => vite.ssrLoadModule(path) as Promise<T>);
}
after(async () => { await (await server)?.close(); });

function refused(message: string): BackendClientError {
  return new BackendClientError({ code: "DOCUMENT_ERROR", message, retryable: false, source: "business" });
}

/** The backend's side: one record per document, checked against the version it was read at. */
class Backend implements WritingApi {
  records = new Map<string, WritingSpecDto>();
  writes: string[] = [];
  failNext: string | null = null;
  /** Answers wait here while set. */
  gate: Promise<void> | null = null;
  private count = 0;

  private async answer(path: string, change?: () => void): Promise<WritingSpecDto> {
    const failure = this.failNext, gate = this.gate;
    this.failNext = null;
    if (failure === null) change?.();
    const view = this.records.get(path) ?? none(path);
    await gate;
    if (failure !== null) throw refused(failure);
    return view;
  }
  private check(path: string, expected: string | null) {
    if ((this.records.get(path)?.version ?? null) !== expected) throw refused("The writing requirements changed after they were opened.");
  }
  put(view: WritingSpecDto) { this.records.set(view.path, view); }
  documentGetWriting = ({ path }: { path: string }) => this.answer(path);
  documentSaveWriting = ({ path, text, enabled, expectedVersion }: { path: string; text: string; enabled: boolean; expectedVersion: string | null }) =>
    this.answer(path, () => {
      this.check(path, expectedVersion);
      this.writes.push(text);
      this.put({ path, status: "saved", text, enabled, version: String(++this.count).padStart(64, "a") });
    });
  documentClearWriting = ({ path, expectedVersion }: { path: string; expectedVersion: string | null }) =>
    this.answer(path, () => { this.check(path, expectedVersion); this.records.delete(path); });
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

async function opened(path = A, records: WritingSpecDto[] = []) {
  const backend = new Backend();
  for (const view of records) backend.put(view);
  const store = createWritingStore(backend);
  store.follow(path, true);
  await settle();
  return { backend, store };
}

test("a turn carries only the author's saved and enabled requirements", () => {
  assert.deepEqual(writingForSubmission(saved), { path: A, version, text: saved.text });
  const omitted: (WritingSpecDto | null)[] = [
    null, none(A), { ...saved, enabled: false },
    { ...saved, status: "changed", issue: "Changed outside Writing." },
    { path: A, status: "damaged", text: null, enabled: null, version, issue: "Damaged." },
  ];
  for (const spec of omitted) assert.equal(writingForSubmission(spec), undefined);
});

test("single requirements can be removed and indented lines stay with theirs", () => {
  const text = "先講結論\r\n\n- 限制\n  - 不比較模型\n\t補充\n最後一項🙂";
  assert.deepEqual(writingItems(text), ["先講結論", "- 限制\n  - 不比較模型\n\t補充", "最後一項🙂"]);
  assert.equal(withoutWritingItem(text, 1), "先講結論\n最後一項🙂");
  assert.equal(withoutWritingItem("只有一項", 0), "");
  assert.deepEqual(writingItems(" \n"), []);
});

test("write, edit, pause, resume and clear go through one saved version each", async () => {
  const { backend, store } = await opened();
  assert.equal(store.getState().view?.status, "none");
  store.edit("先講結論\n");
  assert.equal(writingForSubmission(await store.refresh()), undefined, "a draft is never sent");
  assert.equal(store.getState().draft?.text, "先講結論\n");
  await store.saveDraft();
  assert.equal(store.getState().draft, null);
  assert.equal(store.getState().view?.text, "先講結論\n");
  assert.equal(writingForSubmission(await store.refresh())?.text, "先講結論\n");
  await store.setEnabled(false);
  assert.equal(store.getState().view?.text, "先講結論\n");
  assert.equal(writingForSubmission(await store.refresh()), undefined);
  // Editing while paused keeps the pause.
  store.edit("改過");
  await store.saveDraft();
  assert.equal(store.getState().view?.enabled, false);
  await store.setEnabled(true);
  assert.equal(writingForSubmission(await store.refresh())?.text, "改過");
  store.edit("不要了");
  store.cancel();
  assert.equal(store.getState().draft, null);
  assert.equal(backend.records.get(A)?.text, "改過");
  await store.clear();
  assert.equal(store.getState().view?.status, "none");
  assert.equal(backend.records.size, 0);
});

test("a failed save keeps the draft and never looks saved", async () => {
  const { backend, store } = await opened(A, [saved]);
  store.edit("新的要求");
  backend.failNext = "Disk is full.";
  await store.saveDraft();
  const state = store.getState();
  assert.equal(state.draft?.text, "新的要求");
  assert.match(state.issue ?? "", /Disk is full\..*Nothing you typed was lost/);
  assert.equal(state.view?.text, saved.text);
  assert.equal(state.saving, false);
  assert.deepEqual(backend.writes, []);
  await store.saveDraft();
  assert.equal(store.getState().issue, null);
  assert.equal(store.getState().view?.text, "新的要求");
});

test("a version saved elsewhere is shown and only replaced after the author decides", async () => {
  const { backend, store } = await opened(A, [saved]);
  store.edit("我的草稿");
  backend.put({ ...saved, text: "別處的新版本", version: "2".repeat(64) });
  await store.saveDraft();
  assert.deepEqual(backend.writes, []);
  assert.equal(store.getState().view?.text, "別處的新版本");
  assert.equal(draftIsStale(store.getState()), true);
  await store.saveDraft();
  assert.deepEqual(backend.writes, [], "saving again does not overwrite it");
  store.rebase();
  await store.saveDraft();
  assert.deepEqual(backend.writes, ["我的草稿"]);
});

test("late answers for the previous document are ignored", async () => {
  const { backend, store } = await opened(A, [saved, { ...saved, path: B, text: "B 稿要求", version: "3".repeat(64) }]);
  let open!: () => void;
  for (const start of [() => store.refresh(), () => { store.edit("A 的草稿"); return store.saveDraft(); }]) {
    backend.gate = new Promise((resolve) => { open = resolve; });
    const late = start();
    backend.gate = null;
    store.follow(B, true);
    await settle();
    assert.equal(store.getState().view?.text, "B 稿要求");
    open();
    await late;
    await settle();
    assert.equal(store.getState().path, B);
    assert.equal(store.getState().view?.text, "B 稿要求");
    assert.equal(store.getState().draft, null);
    assert.equal(store.getState().saving, false);
    store.follow(A, true);
    await settle();
  }
  // A failing late save does not disturb the open document either.
  store.edit("再改");
  backend.failNext = "Disk is full.";
  backend.gate = new Promise((resolve) => { open = resolve; });
  const late = store.saveDraft();
  backend.gate = null;
  store.follow(B, true);
  await settle();
  open();
  await late;
  assert.equal(store.getState().issue, null);
  assert.equal(store.getState().view?.text, "B 稿要求");
});

test("requirements changed or deleted outside are re-read when the backend is free again", async () => {
  const { backend, store } = await opened(A, [saved]);
  store.follow(A, false);
  assert.equal(await store.refresh(), null);
  backend.put({ ...saved, text: "外部寫入", status: "changed", version: "4".repeat(64), issue: "Changed outside Writing." });
  store.follow(A, true);
  await settle();
  assert.match(writingStatusText(store.getState()), /Not sent until you save them again/);
  await store.setEnabled(true);
  assert.equal(writingForSubmission(await store.refresh())?.text, "外部寫入");
  backend.records.delete(A);
  store.follow(A, false);
  store.follow(A, true);
  await settle();
  assert.equal(writingStatusText(store.getState()), "Nothing saved for this document.");
});

test("unreadable requirements keep the draft and can be read again", async () => {
  const { backend, store } = await opened(A, [saved]);
  store.edit("草稿");
  backend.failNext = "The writing folder cannot be read.";
  assert.equal(await store.refresh(), null);
  assert.equal(store.getState().view, null);
  assert.match(store.getState().readIssue ?? "", /cannot be read/);
  assert.equal(canSaveDraft(store.getState()), false);
  await store.refresh();
  assert.equal(store.getState().readIssue, null);
  assert.equal(store.getState().draft?.text, "草稿");
});

test("blank, oversized and damaged records cannot be saved over", () => {
  const state: WritingState = { ...INITIAL_WRITING_STATE, path: A, view: saved, draft: { text: "字", baseVersion: version } };
  assert.equal(canSaveDraft(state), true);
  assert.equal(canSaveDraft({ ...state, draft: { text: " \n", baseVersion: version } }), false);
  assert.equal(canSaveDraft({ ...state, draft: { text: "字".repeat(MAX_WRITING_BYTES / 3 + 1), baseVersion: version } }), false);
  assert.equal(canSaveDraft({ ...state, view: { ...saved, status: "damaged", text: null } }), false);
});

test("text chosen in the conversation joins the open document's draft and is saved only by the author", async () => {
  const { backend, store } = await opened(A, [saved, { ...saved, path: B, text: "B 稿要求", version: "3".repeat(64) }]);
  assert.equal(store.add(A, "  限制放在最後一節🙂\n"), true);
  assert.equal(store.getState().draft?.text, "每節先講結論🙂\n不要用條列\n限制放在最後一節🙂");
  assert.deepEqual(backend.writes, []);
  // A second passage joins the same draft; cancelling leaves the saved text alone.
  store.add(A, "第二段");
  assert.match(store.getState().draft?.text ?? "", /限制放在最後一節🙂\n第二段$/);
  store.cancel();
  assert.equal(backend.records.get(A)?.text, saved.text);
  store.add(A, "要存的一句");
  await store.saveDraft();
  assert.match(store.getState().view?.text ?? "", /要存的一句$/);
  // Chosen for A, but B is open now.
  store.follow(B, true);
  await settle();
  assert.equal(store.add(A, "給 A 的一句"), false);
  assert.equal(store.getState().draft, null);
  assert.equal(backend.records.get(B)?.text, "B 稿要求");
  // An added sentence does not overwrite a version saved elsewhere meanwhile.
  store.add(B, "我選的一句");
  backend.put({ ...saved, path: B, text: "別處的新版本", version: "5".repeat(64) });
  await store.saveDraft();
  assert.equal(backend.records.get(B)?.text, "別處的新版本");
  assert.match(store.getState().draft?.text ?? "", /我選的一句$/);
});

test("nothing can be added without an open document or readable requirements", () => {
  const state: WritingState = { ...INITIAL_WRITING_STATE, path: A, view: none(A) };
  assert.equal(canAddToWriting(state, A), true);
  assert.equal(canAddToWriting({ ...state, view: { ...saved, status: "changed" } }, A), true);
  assert.equal(canAddToWriting(INITIAL_WRITING_STATE, null), false);
  assert.equal(canAddToWriting(state, B), false);
  assert.equal(canAddToWriting({ ...state, view: null, readIssue: "Cannot be read." }, A), false);
  assert.equal(canAddToWriting({ ...state, view: { ...none(A), status: "damaged" } }, A), false);
  assert.equal(canAddToWriting({ ...state, saving: true }, A), false);
});

function context(writingSpec?: SubmittedContext["writingSpec"]): SubmittedContext {
  return {
    projectId: "p1", rootPath: "/project/a", permissionMode: "ask", requestedThinkingMode: "normal", skillReferences: [],
    projectRules: { text: "", fingerprint: "0".repeat(64) }, references: [], ...(writingSpec === undefined ? {} : { writingSpec }),
  };
}

test("the sent marker follows the turn's own record, never a local command", async () => {
  const carried = context(writingForSubmission(saved));
  assert.equal(writingSentWith({ submittedContext: carried, localCommand: false }), saved.text);
  assert.equal(writingSentWith({ submittedContext: carried, localCommand: true }), null);
  assert.equal(writingSentWith({ submittedContext: context(), localCommand: false }), null);
  assert.equal(writingSentWith({ submittedContext: null, localCommand: false }), null);

  const { RestoredTurn, ConversationTurns } = await load<typeof import("../src/components/Transcript.tsx")>("/src/components/Transcript.tsx");
  const turn = (kind: TranscriptTurnDto["kind"], submittedContext: SubmittedContext | null): TranscriptTurnDto => ({
    turnId: "1".repeat(32), turnNumber: 1, kind, state: "completed", userText: "改短", assistantText: "好", thinkingMode: "normal",
    failureMessage: null, retryable: false, submittedAt: "", finishedAt: "", toolActivities: [], submittedContext,
  } as unknown as TranscriptTurnDto);
  const restored = (kind: TranscriptTurnDto["kind"], value: SubmittedContext | null) =>
    renderToStaticMarkup(createElement(RestoredTurn, { turn: turn(kind, value) }));
  assert.match(restored("conversational", carried), /Writing requirements: sent<\/summary><pre>每節先講結論🙂/);
  for (const html of [restored("display-only", carried), restored("conversational", context()), restored("conversational", null)]) {
    assert.match(html, /Writing requirements: not sent/);
    assert.doesNotMatch(html, /每節先講結論/);
  }
  const live = (responseKind: "agent" | "command") => renderToStaticMarkup(createElement(ConversationTurns, { turns: [{
    source: "live", key: "k", sessionId: "s", turnId: "t",
    turn: { sessionId: "s", turnId: "t", userText: "改短", assistantText: "好", responseKind, submittedContext: carried },
  }] as never }));
  assert.match(live("agent"), /Writing requirements: sent/);
  assert.match(live("command"), /Writing requirements: not sent/);
});

test("the panel names its document and offers only what the saved state allows", async () => {
  const { WritingPanel } = await load<typeof import("../src/components/WritingPanel.tsx")>("/src/components/WritingPanel.tsx");
  const store = createWritingStore(new Backend());
  const render = (change: Partial<WritingState>, disabled = false) => renderToStaticMarkup(createElement(WritingPanel, {
    state: { ...INITIAL_WRITING_STATE, path: A, view: saved, ...change }, writing: store, disabled, analysis: () => {}, onClose: () => {},
  }));
  const labels = (html: string) => [...html.matchAll(/<button[^>]*>([^<]*)<\/button>/g)].map((match) => match[1]);

  const inUse = render({});
  assert.match(inUse, /notes\.md/);
  assert.match(inUse, /每節先講結論🙂/);
  assert.match(inUse, /In use: sent with each new message/);
  assert.deepEqual(labels(inUse), ["Close", "Remove", "Remove", "Edit", "Pause", "Clear", "Analyze again"]);
  assert.deepEqual(labels(render({ view: { ...saved, enabled: false } })), ["Close", "Remove", "Remove", "Edit", "Resume", "Clear", "Analyze document"]);
  // Nothing saved: no reminder to fill anything in, only the entry.
  const empty = render({ view: none(A) });
  assert.deepEqual(labels(empty), ["Close", "Write", "Analyze document"]);
  assert.doesNotMatch(empty, /should|please|recommend|TBD/i);
  const changed = render({ view: { ...saved, status: "changed", issue: "Changed outside Writing." } });
  assert.deepEqual(labels(changed), ["Close", "Remove", "Remove", "Edit", "Save this version", "Clear", "Analyze document"]);
  assert.deepEqual(labels(render({ view: { path: A, status: "damaged", text: null, enabled: null, version, issue: "Damaged." } })), ["Close", "Clear", "Analyze document"]);
  const unreadable = render({ view: null, readIssue: "The writing folder cannot be read." });
  assert.deepEqual(labels(unreadable), ["Close", "Read again", "Analyze document"]);
  assert.match(unreadable, /cannot be read/);

  const draft = render({ draft: { text: "草稿", baseVersion: version } });
  assert.deepEqual(labels(draft), ["Close", "Save", "Cancel", "Analyze again"]);
  assert.match(draft, /<textarea[^>]*>草稿<\/textarea>/);
  assert.match(draft, /Unsaved changes are not sent/);
  assert.doesNotMatch(draft, /class="primary-button" disabled/);
  assert.match(render({ draft: { text: "草稿", baseVersion: version } }, true), /class="primary-button" disabled/);
  const stale = render({ draft: { text: "草稿", baseVersion: null } });
  assert.match(stale, /changed after you started editing/);
  assert.match(stale, /class="primary-button" disabled/);
  assert.match(stale, /Continue with my draft/);
});

const suggested = (change: Partial<WritingSuggestion> = {}): WritingSuggestion => ({ path: A, text: "例子都放附錄", conflictsWith: null, outcome: null, ...change });

test("a suggestion appears once, for the open document of its own turn", () => {
  const offered = new Set<string>(), turn = { sessionId: "s1", writingSuggestion: { path: A, text: "例子都放附錄" } };
  assert.equal(suggestionFromTurn({ sessionId: "s1" }, A, offered), null);
  assert.equal(suggestionFromTurn(turn, B, offered), null, "another document is open now");
  assert.equal(suggestionFromTurn(turn, null, offered), null);
  assert.deepEqual(suggestionFromTurn(turn, A, offered), suggested());
  assert.equal(suggestionFromTurn(turn, A, offered), null, "ignored once, not offered again here");
  assert.deepEqual(suggestionFromTurn({ sessionId: "s1", writingSuggestion: { path: A, text: "不用條列", conflictsWith: "用條列" } }, A, offered)?.conflictsWith, "用條列");
});

test("accepting a suggestion adds one last line to the version shown", async () => {
  const { backend, store } = await opened(A, [saved]);
  assert.equal(await acceptWritingSuggestion(suggested(), store), "saved");
  assert.deepEqual(backend.writes, ["每節先講結論🙂\n不要用條列\n例子都放附錄"]);
  assert.equal(await acceptWritingSuggestion(suggested(), store), "saved", "already there");
  assert.equal(backend.writes.length, 1);

  const empty = await opened();
  assert.equal(await acceptWritingSuggestion(suggested(), empty.store), "saved");
  assert.deepEqual([empty.backend.records.get(A)?.text, empty.backend.records.get(A)?.enabled], ["例子都放附錄", true]);
  const paused = await opened(A, [{ ...saved, enabled: false }]);
  assert.equal(await acceptWritingSuggestion(suggested(), paused.store), "saved");
  assert.equal(paused.backend.records.get(A)?.enabled, false, "adding does not resume");

  // Saved elsewhere after it was read: reported, not overwritten.
  const stale = await opened(A, [saved]);
  stale.backend.put({ ...saved, text: "別處的新版本", version: "5".repeat(64) });
  assert.equal(await acceptWritingSuggestion(suggested(), stale.store), "failed");
  assert.equal(stale.backend.records.get(A)?.text, "別處的新版本");
  assert.match(stale.store.getState().issue ?? "", /changed after they were opened/);
  // For a document that is no longer open nothing happens.
  assert.equal(await acceptWritingSuggestion(suggested({ path: B }), stale.store), "failed");
});

test("a conflict, an open draft or text changed outside leaves the saving to the author", async () => {
  const { backend, store } = await opened(A, [saved]);
  const against = suggested({ text: "可以用條列", conflictsWith: "不要用條列" });
  assert.equal(await acceptWritingSuggestion(against, store), "conflict");
  assert.deepEqual([backend.writes, store.getState().draft], [[], null]);
  // The author removed the old line, so nothing stands against it any more.
  store.edit("每節先講結論🙂");
  assert.equal(await acceptWritingSuggestion(against, store), "drafted");
  assert.equal(await acceptWritingSuggestion(against, store), "drafted", "a second click repeats nothing");
  assert.equal(store.getState().draft?.text, "每節先講結論🙂\n可以用條列");
  assert.deepEqual(backend.writes, []);
  const changed = await opened(A, [{ ...saved, status: "changed" }]);
  assert.equal(await acceptWritingSuggestion(suggested(), changed.store), "drafted");
  assert.deepEqual(changed.backend.writes, []);
});

test("the suggestion card names its sentence, document and what a click does", async () => {
  const { WritingSuggestionCard } = await load<typeof import("../src/components/WritingSuggestionCard.tsx")>("/src/components/WritingSuggestionCard.tsx");
  const render = (suggestion: WritingSuggestion, change: Partial<WritingState> = {}) => renderToStaticMarkup(createElement(WritingSuggestionCard, {
    suggestion, writing: { ...INITIAL_WRITING_STATE, path: A, view: saved, ...change }, disabled: false, onAccept: () => {},
  }));
  const offer = render(suggested());
  assert.match(offer, /notes\.md.*It is not saved.*<blockquote>例子都放附錄<\/blockquote>.*>Add to requirements<\/button>/s);
  const conflict = render(suggested({ conflictsWith: "不要用條列" }));
  assert.match(conflict, /stays until you change it: 不要用條列.*>Open Writing<\/button>/s);
  assert.match(render(suggested(), { view: { ...saved, enabled: false } }), /are paused/);
  const issue = { issue: "The writing requirements changed after they were opened." };
  assert.match(render(suggested({ outcome: "failed" }), issue), /changed after they were opened/);
  assert.doesNotMatch(render(suggested(), issue), /changed after they were opened/, "a problem of another save is not its own");
  assert.doesNotMatch(render(suggested({ outcome: "saved" })), /<button/);
});
