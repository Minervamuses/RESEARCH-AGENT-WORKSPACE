import assert from "node:assert/strict";
import test, { after } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer, type ViteDevServer } from "vite";

import { validateSubmittedContext, type SubmittedContext, type TranscriptTurnDto } from "../src/protocol.ts";
import {
  linesToAdd, proposalFromTurn, proposalHasEdits, proposalScopeText, trialAction, withProposedLine, writingResultNote, type WritingProposal,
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
  assert.deepEqual(trialAction(edited, "s1", A), { kind: "try", requirements: "讀者是研究所新生" });
  for (const [session, path] of [["s2", A], ["s1", B], ["s1", null]] as const) assert.deepEqual(trialAction(edited, session, path), { kind: "try" });
  // Made without a document: not tied to whichever document is opened next.
  const loose = received(null);
  assert.equal(trialAction(loose, "s1", null).requirements, loose.text);
  assert.deepEqual(trialAction(loose, "s1", A), { kind: "try" });
  assert.match(proposalScopeText(loose, A), /not used for notes\.md/);
  assert.match(proposalScopeText(edited, B), /Made for notes\.md/);
  assert.deepEqual(trialAction({ ...edited, text: " \n" }, "s1", A), { kind: "try" });
  assert.deepEqual(trialAction(null, "s1", A), { kind: "try" });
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
  for (const action of [{ kind: "propose", requirements: "讀者" }, { kind: "try", requirements: " \n" }, { kind: "save" }]) {
    assert.throws(() => validateSubmittedContext(context(action as SubmittedContext["writingAction"])));
  }
});

test("the card separates statements from guesses and stays with its document", async () => {
  const { WritingProposalCard } = await load<typeof import("../src/components/WritingProposalCard.tsx")>("/src/components/WritingProposalCard.tsx");
  const render = (proposal: WritingProposal, path: string | null, canAdd = true) => renderToStaticMarkup(createElement(WritingProposalCard, {
    proposal, path, disabled: false, canAdd, onChange: () => {}, onAdd: () => {}, onDiscard: () => {},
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
});

test("the buttons sit in the composer and answers are labelled, also in saved history", async () => {
  const { WritingActions } = await load<typeof import("../src/components/Composer.tsx")>("/src/components/Composer.tsx");
  const buttons = (disabled: boolean) => renderToStaticMarkup(createElement(WritingActions, { disabled, onStart: () => {} }));
  assert.match(buttons(false), /Propose requirements<\/button>.*Try a passage<\/button>/);
  assert.equal(buttons(true).match(/disabled=""/g)?.length, 2);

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
  assert.doesNotMatch(render(context()), /writing-result-note/);
  assert.equal(writingResultNote(null), null);
});
