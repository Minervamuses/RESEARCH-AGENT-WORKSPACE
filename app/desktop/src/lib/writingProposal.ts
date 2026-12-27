// Proposed writing requirements: what one finished turn handed over, from the
// conversation or from the open document's text, and the text the author makes
// of it. It lives in this window only; saving goes through Writing
// (lib/writingStore.ts).
import type { SubmittedContext, TurnCompletedDto, WritingAnalysisDto } from "../protocol.ts";
import { writingItems, writingTextIssue } from "./writing.ts";

export type WritingActionKind = NonNullable<SubmittedContext["writingAction"]>["kind"];

/** The message shown when the author presses a button without typing anything. */
export const WRITING_ACTION_TEXT: Record<WritingActionKind, string> = {
  propose: "Propose writing requirements from this conversation.",
  try: "Try a passage.",
  analyze: "Analyze this document's writing.",
};

/** What an analysis looked at. It says nothing about any other text or requirements. */
export interface AnalysisBasis { sourceText: string; specVersion: string | null; compared: boolean }

export interface WritingProposal {
  sessionId: string;
  /** The document that was open when the author asked; null when none was. */
  path: string | null;
  /** False when the turn returned nothing usable: nothing is filled in then. */
  received: boolean;
  stated: readonly string[];
  inferred: readonly string[];
  analysis: { basis: AnalysisBasis; findings: Omit<WritingAnalysisDto, "inferred"> } | null;
  /** The author's version. Only `stated` is filled in; observations and guesses wait for the author. */
  text: string;
  /** The last text that is not lost with this proposal: as received, or added to Writing. */
  keptText: string;
  open: boolean;
}

/** The parts of the open document a proposal can depend on. */
export interface ProposalTarget { path: string | null; sourceText: string | null; specVersion: string | null }

/**
 * The proposal of a finished turn, or null when that turn was not asked for one.
 * A new analysis of the same document keeps text the author has not used yet.
 */
export function proposalFromTurn(
  submittedContext: SubmittedContext | null,
  result: Pick<TurnCompletedDto, "sessionId" | "writingProposal" | "writingAnalysis">,
  specVersion: string | null = null, previous: WritingProposal | null = null,
): WritingProposal | null {
  const kind = submittedContext?.writingAction?.kind;
  const document = submittedContext?.documentContext;
  const base = { sessionId: result.sessionId, path: document?.path ?? null, open: true };
  if (kind === "propose") {
    const stated = result.writingProposal?.stated ?? [], text = stated.join("\n");
    return { ...base, received: result.writingProposal !== undefined, stated, inferred: result.writingProposal?.inferred ?? [], analysis: null, text, keptText: text };
  }
  if (kind !== "analyze" || document === undefined) return null;
  const { inferred = [], ...findings } = result.writingAnalysis ?? { observations: [], contradictions: [], worthChecking: [], cannotTell: [] };
  return {
    ...base, received: result.writingAnalysis !== undefined, stated: [], inferred,
    analysis: { basis: { sourceText: document.sourceText, specVersion, compared: submittedContext?.writingSpec !== undefined }, findings },
    text: previous !== null && previous.path === document.path && proposalHasEdits(previous) ? previous.text : "", keptText: "",
  };
}

export function proposalHasEdits(proposal: WritingProposal | null): boolean {
  return proposal !== null && proposal.text.trim() !== "" && proposal.text !== proposal.keptText;
}

const fileName = (path: string) => path.split("/").at(-1) ?? path;

/**
 * Why a proposal cannot be used now, or null. It stays with the document it was
 * made for (or with none), and an analysis also with the exact text and saved
 * requirements it looked at.
 */
export function proposalUnusable(proposal: WritingProposal, target: ProposalTarget): string | null {
  if (proposal.path !== target.path) {
    return proposal.path === null
      ? `Made without a document, so it is not used for ${fileName(target.path ?? "")}.`
      : `Made for ${fileName(proposal.path)}. Open that document to use it.`;
  }
  const basis = proposal.analysis?.basis;
  if (basis === undefined || (basis.sourceText === target.sourceText && basis.specVersion === target.specVersion)) return null;
  return `${basis.sourceText === target.sourceText ? "The saved requirements" : "The document"} changed after this analysis, so it is not used. ` +
    "Your text below is kept: analyze again in Writing to continue with it.";
}

/** One line about where the text goes. */
export function proposalScopeText(proposal: WritingProposal): string {
  return proposal.path === null
    ? "No document is open, so this stays in the conversation. “Try a passage” uses this text."
    : `“Try a passage” uses this text. Nothing is saved for ${fileName(proposal.path)} until you save it in Writing.`;
}

export function withProposedLine(proposal: WritingProposal, line: string): WritingProposal {
  const text = proposal.text.trimEnd();
  return { ...proposal, text: `${text}${text === "" ? "" : "\n"}${line}` };
}

/** What a trial sends: the author's current text of the proposal shown in this conversation. */
export function trialAction(proposal: WritingProposal | null, sessionId: string, target: ProposalTarget): NonNullable<SubmittedContext["writingAction"]> {
  const text = proposal !== null && proposal.sessionId === sessionId && proposalUnusable(proposal, target) === null ? proposal.text : "";
  return text.trim() === "" ? { kind: "try" } : { kind: "try", requirements: text };
}

/** The lines Writing does not hold yet, so adding a proposal twice repeats nothing. */
export function linesToAdd(current: string, text: string): string {
  const present = new Set(writingItems(current).map((item) => item.trim()));
  return writingItems(text).filter((item) => !present.has(item.trim())).join("\n");
}

export function proposalTextIssue(proposal: WritingProposal): string | null {
  return writingTextIssue(proposal.text);
}

/** What the answer of a writing button is, so a sample or proposal is not mistaken for saved text. */
export function writingResultNote(submittedContext: SubmittedContext | null | undefined): string | null {
  switch (submittedContext?.writingAction?.kind) {
    case "propose": return "Proposed requirements. Nothing was saved.";
    case "try": return "Sample passage. It was not saved or added to a document.";
    case "analyze": return "Analysis of the document as it was sent. Nothing was changed or saved.";
    default: return null;
  }
}
