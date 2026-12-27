import { suggestionConflict, type WritingSuggestion } from "../lib/writingSuggestion.ts";
import type { WritingState } from "../lib/writing.ts";

/** One requirement the author stated for the open document. Ignoring it changes nothing. */
export function WritingSuggestionCard({ suggestion, writing, disabled, onAccept }: {
  suggestion: WritingSuggestion; writing: WritingState; disabled: boolean; onAccept: () => void;
}) {
  const name = suggestion.path.split("/").at(-1) ?? suggestion.path;
  const conflict = suggestionConflict(suggestion, writing);
  if (suggestion.outcome === "saved") return <section className="writing-suggestion" aria-label="Suggested requirement"><p role="status">Added to the requirements of {name}: {suggestion.text}</p></section>;
  return <section className="writing-suggestion" aria-label="Suggested requirement">
    <p>Keep this as a requirement for <strong>{name}</strong>? It is not saved, and disappears with your next message.</p>
    <blockquote>{suggestion.text}</blockquote>
    {conflict !== null && <p>It goes against a saved requirement, which stays until you change it: {conflict}</p>}
    {writing.view?.enabled === false && <p>The requirements of this document are paused, so it takes effect when you resume them.</p>}
    {suggestion.outcome === "failed" && writing.issue !== null && <p className="document-error" role="alert">{writing.issue}</p>}
    <button type="button" disabled={disabled || writing.saving} onClick={onAccept}>{conflict === null ? "Add to requirements" : "Open Writing"}</button>
  </section>;
}
