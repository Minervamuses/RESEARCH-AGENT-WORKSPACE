import type { WritingProposal } from "./writingProposal.ts";
import { proposalHasEdits } from "./writingProposal.ts";

/** Everything the author can lose when the window closes. Turns and saved files are already on disk. */
export interface UnsavedState {
  documentPath: string | null;
  documentDirty: boolean;
  requirementsDraft: boolean;
  /** The composer, or the text held for it across a backend restart. */
  message: string;
  references: number;
  proposal: WritingProposal | null;
}

/** Name each unsaved piece of work, in the order it is most costly to lose. */
export function unsavedWork(state: UnsavedState): string[] {
  const work: string[] = [];
  if (state.documentDirty) work.push(`Changes to ${state.documentPath?.split("/").at(-1) ?? "the document"}`);
  const created = state.proposal?.document ?? null;
  if (created !== null && created.createdPath === null && created.text.trim() !== "") work.push("A new document that has not been created");
  else if (proposalHasEdits(state.proposal)) work.push("An edited writing proposal");
  if (state.requirementsDraft) work.push("Writing requirements");
  if (state.message.trim() !== "" || state.references > 0) work.push("An unsent message");
  return work;
}

export function closeQuestion(work: readonly string[]): string {
  return `Close and lose unsaved work?\n\n${work.map((item) => `• ${item}`).join("\n")}\n\nChoose Cancel to go back and save.`;
}
