// The one requirement a turn may suggest for the open document. Only the
// author's click saves it, through the same checked request as Writing.
import type { TurnCompletedDto } from "../protocol.ts";
import { writingItems, type WritingState } from "./writing.ts";
import type { WritingStore } from "./writingStore.ts";

export interface WritingSuggestion { path: string; text: string; conflictsWith: string | null; outcome: "saved" | "failed" | null }

/** The suggestion of a finished turn for the document that is open, once per conversation and wording. */
export function suggestionFromTurn(
  { sessionId, writingSuggestion: found }: Pick<TurnCompletedDto, "sessionId" | "writingSuggestion">, openPath: string | null, offered: Set<string>,
): WritingSuggestion | null {
  if (found === undefined || found.path !== openPath) return null;
  const key = JSON.stringify([sessionId, found.path, found.text]);
  if (offered.has(key)) return null;
  offered.add(key);
  return { path: found.path, text: found.text, conflictsWith: found.conflictsWith ?? null, outcome: null };
}

/** The requirement it goes against, while that line is still there. */
export function suggestionConflict({ conflictsWith }: WritingSuggestion, { draft, view }: WritingState): string | null {
  const lines = writingItems(draft?.text ?? view?.text ?? "").map((line) => line.trim());
  return conflictsWith !== null && lines.includes(conflictsWith) ? conflictsWith : null;
}

/**
 * Save it as the last line. With a conflict nothing changes and the author edits
 * the requirements; with an unsaved draft, or text changed outside Writing, it
 * joins the draft instead, which the author saves.
 */
export async function acceptWritingSuggestion(
  suggestion: WritingSuggestion, store: Pick<WritingStore, "getState" | "add" | "append">,
): Promise<"saved" | "drafted" | "conflict" | "failed"> {
  const state = store.getState();
  if (state.path !== suggestion.path) return "failed";
  if (suggestionConflict(suggestion, state) !== null) return "conflict";
  const present = writingItems(state.draft?.text ?? state.view?.text ?? "").some((line) => line.trim() === suggestion.text);
  if (state.draft !== null || state.view?.status === "changed") return present || store.add(suggestion.path, suggestion.text) ? "drafted" : "failed";
  return present || await store.append(suggestion.text) ? "saved" : "failed";
}
