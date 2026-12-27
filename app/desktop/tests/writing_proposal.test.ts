import assert from "node:assert/strict";
import test, { after } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer, type ViteDevServer } from "vite";

import { validateSubmittedContext, type SubmittedContext, type TranscriptTurnDto, type WritingAnalysisDto } from "../src/protocol.ts";
import {
  afterCreation, creationAttempt, draftAction, linesToAdd, newDocumentIssue, proposalFromTurn, proposalHasEdits, proposalUnusable, replacesWork,
  trialAction, withProposedLine, writingResultNote,
  type ProposalTarget, type WritingProposal,
} from "../src/lib/writingProposal.ts";

const A = "/project/a/notes.md", B = "/project/a/other.md";
const digest = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";

let server: Promise<ViteDevServer> | undefined;
function load<T>(path: string): Promise<T> {
  server ??= createServer({
    configFile: false, root: new URL("..", import.meta.url).pathname,
    server: { middlewareMode: true, hmr: false, ws: false }, appType: "custom",
  });
  return server.then((vite) => vite.ssrLoadModule(path) as Promise<T>);
}
after(async () => { await (await server)?.close(); });

function context(action?: SubmittedContext["writingAction"], path: string | null = A): SubmittedContext {
  return {
    projectId: "p1", rootPath: "/project/a", permissionMode: "ask", requestedThinkingMode: "normal", skillReferences: [],
    projectRules: { text: "", fingerprint: digest }, references: [],
    ...(path === null ? {} : { documentContext: { rootPath: "/project/a", path, editorRevision: 0, sourceText: "正文", diskFingerprint: digest } }),
    ...(action === undefined ? {} : { writingAction: action }),
  };
}
const result = (writingProposal?: { stated: string[]; inferred: string[] }) => ({ sessionId: "s1", ...(writingProposal === undefined ? {} : { writingProposal }) });
const at = (path: string | null, sourceText: string | null = "正文", specVersion: string | null = null): ProposalTarget => ({ path, sourceText, specVersion });
const received = (path: string | null = A): WritingProposal =>
  proposalFromTurn(context({ kind: "propose" }, path), result({ stated: ["讀者是大學部學生", "先講結論"], inferred: ["語氣正式"] }))!;

test("only what the author said is filled in, and only from the structured result", () => {
  const proposal = received();
  assert.equal(proposal.text, "讀者是大學部學生\n先講結論");
  assert.deepEqual(proposal.inferred, ["語氣正式"]);
  assert.equal(proposal.path, A);
  const none = proposalFromTurn(context({ kind: "propose" }), result())!;
  assert.deepEqual([none.received, none.text, none.stated], [false, "", []]);
  // Ordinary turns and trials never open a proposal, whatever they return.
  assert.equal(proposalFromTurn(context(), result({ stated: ["x"], inferred: [] })), null);
  assert.equal(proposalFromTurn(context({ kind: "try" }), result()), null);
  assert.equal(proposalFromTurn(null, result()), null);
});

test("a trial sends the author's version, only where the proposal belongs", () => {
  const edited = { ...received(), text: "讀者是研究所新生" };
  assert.deepEqual(trialAction(edited, "s1", at(A, "改過的正文", "2")), { kind: "try", requirements: "讀者是研究所新生" });
  for (const [session, path] of [["s2", A], ["s1", B], ["s1", null]] as const) assert.deepEqual(trialAction(edited, session, at(path)), { kind: "try" });
  // Made without a document: not tied to whichever document is opened next.
  const loose = received(null);
  assert.equal(trialAction(loose, "s1", at(null, null)).requirements, loose.text);
  assert.deepEqual(trialAction(loose, "s1", at(A)), { kind: "try" });
  assert.match(proposalUnusable(loose, at(A))!, /not used for notes\.md/);
  assert.match(proposalUnusable(edited, at(B))!, /Made for notes\.md/);
  assert.deepEqual(trialAction({ ...edited, text: " \n" }, "s1", at(A)), { kind: "try" });
  assert.deepEqual(trialAction(null, "s1", at(A)), { kind: "try" });
});

test("guesses join only when the author picks them, and edits are noticed", () => {
  const proposal = received();
  assert.equal(proposalHasEdits(proposal), false);
  const picked = withProposedLine(proposal, "語氣正式");
  assert.equal(picked.text, "讀者是大學部學生\n先講結論\n語氣正式");
  assert.equal(proposalHasEdits(picked), true);
  assert.equal(proposalHasEdits({ ...picked, keptText: picked.text }), false);
  assert.equal(withProposedLine({ ...proposal, text: "" }, "語氣正式").text, "語氣正式");
  assert.equal(linesToAdd("先講結論\n不要條列", picked.text), "讀者是大學部學生\n語氣正式");
  assert.equal(linesToAdd(picked.text, picked.text), "");
});

test("the submission accepts requirements only with a trial", () => {
  validateSubmittedContext(context({ kind: "propose" }));
  validateSubmittedContext(context({ kind: "try", requirements: "讀者🙂" }, null));
  for (const action of [{ kind: "propose", requirements: "讀者" }, { kind: "try", requirements: " \n" }, { kind: "save" }, { kind: "analyze", requirements: "讀者" }]) {
    assert.throws(() => validateSubmittedContext(context(action as SubmittedContext["writingAction"])));
  }
  validateSubmittedContext(context({ kind: "analyze" }));
  assert.throws(() => validateSubmittedContext(context({ kind: "analyze" }, null)), /needs the open document/);
  validateSubmittedContext(context({ kind: "draft", requirements: "讀者是研究所新生" }, null));
  assert.throws(() => validateSubmittedContext(context({ kind: "draft" })), /without the open one/);
});

const findings: WritingAnalysisDto = {
  observations: [{ text: "先寫方法再寫限制", evidence: "本研究尚未進行使用者實驗", line: 7 }], inferred: ["可能投教育科技期刊"],
  contradictions: [{ text: "與「不用條列」相反", evidence: "- 步驟一", line: 3 }], worthChecking: [], cannotTell: [],
};
const analyzed = (specVersion: string | null = null, previous: WritingProposal | null = null) => {
  const submitted = { ...context({ kind: "analyze" }), ...(specVersion === null ? {} : { writingSpec: { path: A, version: specVersion, text: "不用條列" } }) };
  return proposalFromTurn(submitted, { sessionId: "s1", writingAnalysis: findings }, specVersion, previous)!;
};

test("an analysis fills in nothing and serves only the text and requirements it looked at", () => {
  const analysis = analyzed("1");
  assert.deepEqual([analysis.text, analysis.stated, analysis.inferred], ["", [], ["可能投教育科技期刊"]]);
  assert.equal(proposalUnusable(analysis, at(A, "正文", "1")), null);
  assert.match(proposalUnusable(analysis, at(A, "正文。", "1"))!, /^The document changed after this analysis/);
  for (const version of [null, "2"]) assert.match(proposalUnusable(analysis, at(A, "正文", version))!, /^The saved requirements changed/);
  assert.match(proposalUnusable(analysis, at(B, "正文", "1"))!, /Made for notes\.md/);
  const picked = withProposedLine(analysis, "先寫方法再寫限制");
  assert.deepEqual(trialAction(picked, "s1", at(A, "正文", "1")), { kind: "try", requirements: "先寫方法再寫限制" });
  assert.deepEqual(trialAction(picked, "s1", at(A, "正文", null)), { kind: "try" });
  // Analyzing again keeps the author's text, but not text of another document or text already added.
  assert.equal(analyzed("2", picked).text, "先寫方法再寫限制");
  assert.equal(analyzed("2", { ...picked, keptText: picked.text }).text, "");
  assert.equal(analyzed("2", { ...picked, path: B }).text, "");
  const nothing = proposalFromTurn(context({ kind: "analyze" }), result())!;
  assert.deepEqual([nothing.received, nothing.text], [false, ""]);
});

const drafted = (previous: WritingProposal | null = null, extra: object = {}) => proposalFromTurn(
  context({ kind: "draft" }, null), { ...result(), writingDocument: { fileName: "lecture.md", text: "# 第一課\n" }, ...extra }, null, previous)!;
const ids = () => { let next = 0; return () => String(++next).padStart(32, "0"); };

test("a new document keeps the author's requirements and takes only a drafted text", () => {
  // The first draft brings what the author said; guesses stay outside.
  const first = drafted(null, { writingProposal: { stated: ["學生會 Python"], inferred: ["篇幅短"] } });
  assert.deepEqual([first.path, first.text, first.inferred, first.document?.fileName, first.document?.text], [null, "學生會 Python", ["篇幅短"], "lecture.md", "# 第一課\n"]);
  // Later drafts replace the text only, also when the author emptied the requirements.
  for (const text of ["學生會 Python 與 NumPy", ""]) {
    const again = drafted({ ...first, text, document: { ...first.document!, fileName: "week1.md" } }, { writingProposal: { stated: ["舊要求"], inferred: [] } });
    assert.deepEqual([again.text, again.document?.fileName, again.document?.text], [text, "week1.md", "# 第一課\n"]);
  }
  assert.deepEqual(draftAction({ ...first, text: "學生會 NumPy" }, "s1"), { kind: "draft", requirements: "學生會 NumPy" });
  // Requirements of an existing document or another conversation do not travel to a new one.
  assert.deepEqual(draftAction(received(), "s1"), { kind: "draft" });
  assert.deepEqual(draftAction(first, "s2"), { kind: "draft" });
  assert.equal(drafted(received()).text, "");
  // Without a usable text nothing is filled in, and an earlier text stays.
  const missing = drafted(null, { writingDocument: undefined });
  assert.deepEqual([missing.received, missing.document?.text, missing.document?.fileName], [false, "", ""]);
  assert.match(missing.document!.issue!, /did not contain a text/);
  assert.equal(drafted(first, { writingDocument: undefined }).document?.text, "# 第一課\n");
  // A sample is never a document.
  assert.equal(proposalFromTurn(context({ kind: "try" }, null), { ...result(), writingDocument: { fileName: "x.md", text: "x" } }), null);
});

test("an attempt is bound to what the author saw, and only a change makes a new one", () => {
  const next = ids();
  const proposal = { ...drafted(), text: "學生會 Python" };
  assert.match(newDocumentIssue({ ...proposal, document: { ...proposal.document!, fileName: " " } })!, /Name the file/);
  for (const name of ["lecture", "lecture.docx", ".md", "notes/.tex"]) assert.match(newDocumentIssue({ ...proposal, document: { ...proposal.document!, fileName: name } })!, /must end in/);
  assert.match(newDocumentIssue({ ...proposal, document: { ...proposal.document!, text: "\n" } })!, /no text/);
  assert.equal(newDocumentIssue(proposal), null);
  const attempt = creationAttempt(proposal, next);
  assert.deepEqual(attempt, { operationId: "1".padStart(32, "0"), path: "lecture.md", text: "# 第一課\n", requirements: "學生會 Python" });
  const tried = { ...proposal, document: { ...proposal.document!, attempt } };
  assert.equal(creationAttempt(tried, next), attempt);
  assert.notEqual(creationAttempt({ ...tried, text: "學生會 NumPy" }, next).operationId, attempt.operationId);
  assert.notEqual(creationAttempt({ ...tried, document: { ...tried.document, fileName: "b.md" } }, next).operationId, attempt.operationId);
  assert.equal("requirements" in creationAttempt({ ...tried, text: " \n" }, next), false);

  assert.equal(afterCreation(tried, A, true, null), null);
  const partial = afterCreation(tried, A, true, "The disk is full.")!;
  // What is left belongs to the created file, and keeps the confirmed values for the retry.
  assert.deepEqual([partial.path, partial.document?.createdPath, partial.document?.issue, partial.document?.attempt], [A, A, "The disk is full.", attempt]);
  assert.equal(proposalUnusable(partial, at(A)), null);
  assert.match(proposalUnusable(afterCreation(tried, A, false, null)!, at(B))!, /Open that document/);
});

test("starting over asks first when text would be lost", () => {
  const document = drafted(), edited = { ...received(), text: "改過" };
  for (const kind of ["propose", "analyze", "draft"] as const) {
    assert.equal(replacesWork(document, kind, "s1", A), true, kind);
    assert.equal(replacesWork(received(), kind, "s1", A), false, kind);
    assert.equal(replacesWork(edited, kind, "s1", A), kind !== "analyze", kind);
  }
  assert.equal(replacesWork(edited, "analyze", "s1", B), true);
  assert.equal(replacesWork({ ...received(null), text: "改過" }, "draft", "s1", null), false);
  assert.equal(replacesWork({ ...received(null), text: "改過" }, "draft", "s2", null), true);
  assert.equal(replacesWork(document, "try", "s1", A), false);
  assert.equal(replacesWork(null, "draft", "s1", A), false);
  assert.equal(replacesWork(afterCreation(document, A, true, "x"), "propose", "s1", A), false);
});

test("the card shows the file, its text and its requirements before anything is created", async () => {
  const { WritingProposalCard } = await load<typeof import("../src/components/WritingProposalCard.tsx")>("/src/components/WritingProposalCard.tsx");
  const render = (proposal: WritingProposal, path: string | null) => renderToStaticMarkup(createElement(WritingProposalCard, {
    proposal, unusable: proposalUnusable(proposal, at(path)), disabled: false, canAdd: true,
    onChange: () => {}, onAdd: () => {}, onCreate: () => {}, onOpenCreated: () => {}, onDiscard: () => {},
  }));
  const proposal = drafted(null, { writingProposal: { stated: ["學生會 Python"], inferred: ["篇幅短"] } });
  const html = render(proposal, A);
  assert.match(html, /<summary>New document<\/summary>/);
  assert.match(html, /value="lecture\.md"/);
  assert.match(html, /># 第一課\n<\/textarea>/);
  assert.match(html, />學生會 Python<\/textarea>/);
  assert.match(html, /class="primary-button">Create document and use the requirements above</);
  assert.doesNotMatch(html, /Add to Writing|not used for notes\.md/);
  assert.match(render({ ...proposal, text: "" }, null), /class="primary-button">Create document without requirements</);
  assert.match(render({ ...proposal, document: { ...proposal.document!, fileName: "" } }, null), /class="primary-button" disabled="".*/s);
  const left = render(afterCreation(proposal, B, true, "The document was created, but its requirements were not saved.")!, B);
  assert.match(left, /other\.md was created\./);
  assert.match(left, /Save confirmed requirements again/);
  assert.match(left, /Add to Writing/);
  assert.doesNotMatch(left, /Create document|Open document</);
  assert.match(render(afterCreation(proposal, B, false, null)!, A), /Open document<\/button>/);
});

test("the card separates statements from guesses and stays with its document", async () => {
  const { WritingProposalCard } = await load<typeof import("../src/components/WritingProposalCard.tsx")>("/src/components/WritingProposalCard.tsx");
  const render = (proposal: WritingProposal, path: string | null, canAdd = true, version: string | null = null) => renderToStaticMarkup(createElement(WritingProposalCard, {
    proposal, unusable: proposalUnusable(proposal, at(path, "正文", version)), disabled: false, canAdd, onChange: () => {}, onAdd: () => {}, onCreate: () => {}, onOpenCreated: () => {}, onDiscard: () => {},
  }));
  const add = /<button type="button"( disabled="")?>Add to Writing<\/button>/;
  const own = render(received(), A);
  assert.ok(own.indexOf("You said") < own.indexOf("讀者是大學部學生") && own.indexOf("讀者是大學部學生") < own.indexOf("Guesses, not filled in below"));
  assert.match(own, />讀者是大學部學生\n先講結論<\/textarea>/);
  assert.equal(add.exec(own)?.[1], undefined);
  assert.equal(add.exec(render(received(), B))?.[1], ' disabled=""');
  assert.equal(add.exec(render(received(), A, false))?.[1], ' disabled=""');
  assert.doesNotMatch(render(received(null), A), /Add to Writing/);
  const empty = render(proposalFromTurn(context({ kind: "propose" }), result())!, A);
  assert.match(empty, /nothing is filled in/);
  assert.match(empty, /<textarea rows="4"><\/textarea>/);

  const compared = render(withProposedLine(analyzed("1"), "先寫方法再寫限制"), A, true, "1");
  const order = ["Seen in the text", "先寫方法再寫限制", "Line 7: 本研究尚未進行使用者實驗", "Guesses", "可能投教育科技期刊", "Compared with your saved requirements",
    "Clearly contradicts one", "Line 3: - 步驟一", "Worth checking", "Cannot tell from the text", "These lists can miss things"].map((part) => compared.indexOf(part));
  assert.ok(order.every((position, index) => position > (order[index - 1] ?? 0)), String(order));
  assert.equal(add.exec(compared)?.[1], undefined);
  const stale = render(withProposedLine(analyzed("1"), "先寫方法再寫限制"), A, true, null);
  assert.match(stale, /analyze again in Writing/);
  assert.equal(add.exec(stale)?.[1], ' disabled=""');
  assert.match(stale, />先寫方法再寫限制<\/textarea>/);
  assert.doesNotMatch(render(analyzed(), A), /Compared with your saved requirements/);
});

test("the buttons sit in the composer and answers are labelled, also in saved history", async () => {
  const { WritingActions } = await load<typeof import("../src/components/Composer.tsx")>("/src/components/Composer.tsx");
  const buttons = (disabled: boolean) => renderToStaticMarkup(createElement(WritingActions, { disabled, onStart: () => {} }));
  assert.match(buttons(false), /Propose requirements<\/button>.*Try a passage<\/button>.*Draft new document<\/button>/);
  assert.equal(buttons(true).match(/disabled=""/g)?.length, 3);

  const { Transcript } = await load<typeof import("../src/components/Transcript.tsx")>("/src/components/Transcript.tsx");
  const turn = (submittedContext: SubmittedContext): TranscriptTurnDto => ({
    turnId: "00000000000040008000000000000001", turnNumber: 1, kind: "conversational", state: "completed", timestamp: "2026-12-27T00:00:00Z",
    userText: "試寫研究動機", submittedContext, assistantText: "範例段落。", failureCode: null, failureMessage: null, failureRetryable: null, toolActivities: [],
  });
  const render = (submittedContext: SubmittedContext) => renderToStaticMarkup(createElement(Transcript, {
    turns: [{ source: "restored", key: "1", sessionId: "s1", turnId: "00000000000040008000000000000001", turnNumber: 1, turn: turn(submittedContext) }] as never,
    transcriptRef: { current: null }, endRef: { current: null },
  }));
  const tried = render(context({ kind: "try", requirements: "讀者是研究所新生" }));
  assert.match(tried, /Sample passage\. It was not saved or added to a document\./);
  assert.match(tried, /Requirements tried in this turn, not saved<\/summary><pre>讀者是研究所新生/);
  assert.match(render(context({ kind: "propose" })), /Proposed requirements\. Nothing was saved\./);
  assert.match(render({ ...context({ kind: "analyze" }), writingSpec: { path: A, version: digest, text: "不用條列" } }), /sent for comparison.*Analysis of the document as it was sent/s);
  assert.match(render(context({ kind: "draft" }, null)), /Draft of a new document\. No file was created\./);
  assert.doesNotMatch(render(context()), /writing-result-note/);
  assert.equal(writingResultNote(null), null);
});
