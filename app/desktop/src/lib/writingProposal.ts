// Proposed writing requirements: what one finished turn handed over, from the
// conversation or from the open document's text, and the text the author makes
// of it. A proposal for a new document also holds that document's text until
// the author creates the file. It lives in this window only; saving goes through Writing
// (lib/writingStore.ts).
import type { MethodParams, SubmittedContext, TurnCompletedDto, WritingAnalysisDto } from "../protocol.ts";
import { writingItems, writingTextIssue } from "./writing.ts";

export type WritingActionKind = NonNullable<SubmittedContext["writingAction"]>["kind"];

/** The message shown when the author presses a button without typing anything. */
export const WRITING_ACTION_TEXT: Record<WritingActionKind, string> = {
  propose: "Propose writing requirements from this conversation.",
  try: "Try a passage.",
  analyze: "Analyze this document's writing.",
  draft: "Draft a new document.",
};

/** What an analysis looked at. It says nothing about any other text or requirements. */
export interface AnalysisBasis { sourceText: string; specVersion: string | null; compared: boolean }

/** The text of a document that is not a file yet, and what happened when the author created it. */
export interface NewDocument {
  /** Relative to the project folder. */
  fileName: string;
  text: string;
  /** What the last attempt sent. The same values keep its identity, so repeating it cannot make a second file. */
  attempt: MethodParams["document.create"] | null;
  issue: string | null;
  /** The file once it exists; what can be left then is opening it, or saving the requirements of the attempt. */
  createdPath: string | null;
}

export interface WritingProposal {
  sessionId: string;
  /** The document that was open when the author asked; null when none was. */
  path: string | null;
  /** False when the turn returned nothing usable: nothing is filled in then. */
  received: boolean;
  stated: readonly string[];
  inferred: readonly string[];
  analysis: { basis: AnalysisBasis; findings: Omit<WritingAnalysisDto, "inferred"> } | null;
  document: NewDocument | null;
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
  result: Pick<TurnCompletedDto, "sessionId" | "writingProposal" | "writingAnalysis" | "writingDocument">,
  specVersion: string | null = null, previous: WritingProposal | null = null,
): WritingProposal | null {
  const kind = submittedContext?.writingAction?.kind;
  const document = submittedContext?.documentContext;
  const base = { sessionId: result.sessionId, path: document?.path ?? null, open: true };
  if (kind === "propose" || kind === "draft") {
    const stated = result.writingProposal?.stated ?? [], text = stated.join("\n");
    const proposal: WritingProposal = {
      ...base, received: result.writingProposal !== undefined, stated, inferred: result.writingProposal?.inferred ?? [], analysis: null, document: null, text, keptText: text,
    };
    if (kind === "propose") return proposal;
    // Requirements the author already has for the new document stay as they are, also when emptied on purpose.
    const prior = previous !== null && previous.path === null && previous.sessionId === result.sessionId ? previous : null;
    const drafted = result.writingDocument;
    return { ...(prior ?? proposal), open: true, document: {
      fileName: prior?.document?.fileName || (drafted?.fileName ?? ""), text: drafted?.text ?? prior?.document?.text ?? "", attempt: null, createdPath: null,
      issue: drafted === undefined ? "The answer did not contain a text the app can use, so none was filled in. Draft again, or write it yourself." : null,
    } };
  }
  if (kind !== "analyze" || document === undefined) return null;
  const { inferred = [], ...findings } = result.writingAnalysis ?? { observations: [], contradictions: [], worthChecking: [], cannotTell: [] };
  return {
    ...base, received: result.writingAnalysis !== undefined, stated: [], inferred, document: null,
    analysis: { basis: { sourceText: document.sourceText, specVersion, compared: submittedContext?.writingSpec !== undefined }, findings },
    text: previous !== null && previous.path === document.path && proposalHasEdits(previous) ? previous.text : "", keptText: "",
  };
}

export function proposalHasEdits(proposal: WritingProposal | null): boolean {
  return proposal !== null && proposal.text.trim() !== "" && proposal.text !== proposal.keptText;
}

/** Whether starting this operation drops text that is not kept anywhere else. */
export function replacesWork(proposal: WritingProposal | null, kind: WritingActionKind, sessionId: string, path: string | null): boolean {
  if (proposal === null || kind === "try") return false;
  if (proposal.document !== null && proposal.document.createdPath === null && proposal.document.text.trim() !== "") return true;
  const carried = kind === "draft" ? proposal.path === null && proposal.sessionId === sessionId : kind === "analyze" && proposal.path === path;
  return !carried && proposalHasEdits(proposal);
}

export const fileName = (path: string) => path.split("/").at(-1) ?? path;

/**
 * Why a proposal cannot be used now, or null. It stays with the document it was
 * made for (or with none), and an analysis also with the exact text and saved
 * requirements it looked at.
 */
export function proposalUnusable(proposal: WritingProposal, target: ProposalTarget): string | null {
  if (proposal.path !== target.path) {
    return proposal.path === null
      ? `Made without a document, so it is not used for ${fileName(target.path ?? "")}. “Draft new document” can use it.`
      : `Made for ${fileName(proposal.path)}. Open that document to use it.`;
  }
  const basis = proposal.analysis?.basis;
  if (basis === undefined || (basis.sourceText === target.sourceText && basis.specVersion === target.specVersion)) return null;
  return `${basis.sourceText === target.sourceText ? "The saved requirements" : "The document"} changed after this analysis, so it is not used. ` +
    "Your text below is kept: analyze again in Writing to continue with it.";
}

/** One line about where the text goes. */
export function proposalScopeText(proposal: WritingProposal): string {
  if (proposal.document !== null && proposal.document.createdPath === null) {
    return "For the new document below. Both are only in this window until you create the document.";
  }
  return proposal.path === null
    ? "No document is open, so this stays in the conversation. “Try a passage” and “Draft new document” use this text."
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

/** What a new draft sends: the author's current requirements for it, never those of an existing document. */
export function draftAction(proposal: WritingProposal | null, sessionId: string): NonNullable<SubmittedContext["writingAction"]> {
  const text = proposal !== null && proposal.sessionId === sessionId && proposal.path === null ? proposal.text : "";
  return text.trim() === "" ? { kind: "draft" } : { kind: "draft", requirements: text };
}

/** Why the document cannot be created yet, or null; the backend checks the rest. */
export function newDocumentIssue({ text, document }: WritingProposal): string | null {
  if (document === null) return null;
  if (document.fileName.trim() === "") return "Name the file first.";
  if (!/[^/]\.(md|markdown|tex)$/i.test(document.fileName.trim())) return "The name must end in .md, .markdown, or .tex.";
  if (document.text.trim() === "") return "The document has no text yet.";
  return writingTextIssue(text);
}

/** Exactly what the author sees, bound to one operation. Repeating an attempt with the same values keeps its identity. */
export function creationAttempt(proposal: WritingProposal, newId: () => string): MethodParams["document.create"] {
  const { fileName = "", text = "", attempt = null } = proposal.document ?? {};
  const requirements = proposal.text.trim() === "" ? undefined : proposal.text;
  if (attempt !== null && attempt.path === fileName.trim() && attempt.text === text && attempt.requirements === requirements) return attempt;
  return { operationId: newId(), path: fileName.trim(), text, ...(requirements === undefined ? {} : { requirements }) };
}

/** After the file exists: nothing left to do, or the proposal of that file with what is still missing. */
export function afterCreation(proposal: WritingProposal, path: string, opened: boolean, issue: string | null): WritingProposal | null {
  if (opened && issue === null) return null;
  return { ...proposal, path, open: true, document: proposal.document && { ...proposal.document, createdPath: path, issue } };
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
    case "draft": return "Draft of a new document. No file was created.";
    case "analyze": return "Analysis of the document as it was sent. Nothing was changed or saved.";
    default: return null;
  }
}
