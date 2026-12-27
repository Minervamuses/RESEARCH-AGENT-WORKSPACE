// A proposal of writing requirements: what one finished turn handed over, and
// the text the author makes of it. It lives in this window only; saving goes
// through Writing (lib/writingStore.ts).
import type { SubmittedContext, TurnCompletedDto } from "../protocol.ts";
import { writingItems, writingTextIssue } from "./writing.ts";

export type WritingActionKind = NonNullable<SubmittedContext["writingAction"]>["kind"];

/** The message shown when the author presses a button without typing anything. */
export const WRITING_ACTION_TEXT: Record<WritingActionKind, string> = {
  propose: "Propose writing requirements from this conversation.",
  try: "Try a passage.",
};

export interface WritingProposal {
  sessionId: string;
  /** The document that was open when the author asked; null when none was. */
  path: string | null;
  /** False when the turn returned no usable proposal: nothing is filled in then. */
  received: boolean;
  stated: readonly string[];
  inferred: readonly string[];
  /** The author's version, prefilled with `stated` only. */
  text: string;
  /** The last text that is not lost with this proposal: as received, or added to Writing. */
  keptText: string;
  open: boolean;
}

/** The proposal of a finished turn, or null when that turn was not asked for one. */
export function proposalFromTurn(submittedContext: SubmittedContext | null, result: Pick<TurnCompletedDto, "sessionId" | "writingProposal">): WritingProposal | null {
  if (submittedContext?.writingAction?.kind !== "propose") return null;
  const stated = result.writingProposal?.stated ?? [];
  const text = stated.join("\n");
  return {
    sessionId: result.sessionId, path: submittedContext.documentContext?.path ?? null,
    received: result.writingProposal !== undefined,
    stated, inferred: result.writingProposal?.inferred ?? [], text, keptText: text, open: true,
  };
}

export function proposalHasEdits(proposal: WritingProposal | null): boolean {
  return proposal !== null && proposal.text.trim() !== "" && proposal.text !== proposal.keptText;
}

/** A proposal stays with the document it was made for, and with none when none was open. */
export function proposalApplies(proposal: WritingProposal, path: string | null): boolean {
  return proposal.path === path;
}

export function withProposedLine(proposal: WritingProposal, line: string): WritingProposal {
  const text = proposal.text.trimEnd();
  return { ...proposal, text: `${text}${text === "" ? "" : "\n"}${line}` };
}

/** What a trial sends: the author's current text of the proposal shown in this conversation. */
export function trialAction(proposal: WritingProposal | null, sessionId: string, path: string | null): NonNullable<SubmittedContext["writingAction"]> {
  const text = proposal !== null && proposal.sessionId === sessionId && proposalApplies(proposal, path) ? proposal.text : "";
  return text.trim() === "" ? { kind: "try" } : { kind: "try", requirements: text };
}

/** The lines Writing does not hold yet, so adding a proposal twice repeats nothing. */
export function linesToAdd(current: string, text: string): string {
  const present = new Set(writingItems(current).map((item) => item.trim()));
  return writingItems(text).filter((item) => !present.has(item.trim())).join("\n");
}

/** One line about how the proposal relates to what is open now. */
export function proposalScopeText(proposal: WritingProposal, path: string | null): string {
  const name = (value: string) => value.split("/").at(-1) ?? value;
  if (!proposalApplies(proposal, path)) {
    return proposal.path === null
      ? `Made without a document, so it is not used for ${name(path ?? "")}.`
      : `Made for ${name(proposal.path)}. Open that document to use it.`;
  }
  return proposal.path === null
    ? "No document is open, so this stays in the conversation. “Try a passage” uses this text."
    : `“Try a passage” uses this text. Nothing is saved for ${name(proposal.path)} until you save it in Writing.`;
}

export function proposalTextIssue(proposal: WritingProposal): string | null {
  return writingTextIssue(proposal.text);
}

/** What the answer of a writing button is, so a sample or proposal is not mistaken for saved text. */
export function writingResultNote(submittedContext: SubmittedContext | null | undefined): string | null {
  switch (submittedContext?.writingAction?.kind) {
    case "propose": return "Proposed requirements. Nothing was saved.";
    case "try": return "Sample passage. It was not saved or added to a document.";
    default: return null;
  }
}
