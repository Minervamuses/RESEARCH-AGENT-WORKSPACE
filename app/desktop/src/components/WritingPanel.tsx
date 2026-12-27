import { useEffect, useRef } from "react";

import type { SubmittedContext } from "../protocol.ts";
import type { WritingStore } from "../lib/writingStore.ts";
import { writingResultNote } from "../lib/writingProposal.ts";
import { canSaveDraft, draftIsStale, withoutWritingItem, writingItems, writingSentWith, writingStatusText, writingTextIssue, type WritingState } from "../lib/writing.ts";

export const WRITING_PANEL_ID = "writing-panel";

/** The open document's saved requirements: read, edit as a draft, pause and clear. Never touches the document text. */
export function WritingPanel({ state, writing, disabled, analysis, onClose }: {
  state: WritingState;
  writing: WritingStore;
  /** Another operation is running: nothing can be saved now, typing stays possible. */
  disabled: boolean;
  /** Ask for an analysis of the text in the editor; null while no conversation can take it. */
  analysis: (() => void) | null;
  onClose: () => void;
}) {
  const { view, draft } = state;
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const editRef = useRef<HTMLButtonElement>(null);
  const editing = draft !== null;
  const stale = draftIsStale(state);
  const wasEditing = useRef(false);
  useEffect(() => {
    if (editing) inputRef.current?.focus();
    else if (wasEditing.current) editRef.current?.focus();
    wasEditing.current = editing;
  }, [editing]);
  useEffect(() => {
    const input = inputRef.current;
    if (state.added === 0 || input === null) return;
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);
    input.scrollTop = input.scrollHeight;
  }, [state.added]);
  const name = state.path?.split("/").at(-1) ?? "";
  const locked = disabled || state.saving;
  const clearable = view !== null && view.version !== null && (draft === null || view.status === "damaged");
  const textIssue = draft === null ? null : writingTextIssue(draft.text);
  const onClear = () => {
    if (window.confirm(`Delete the saved requirements for ${name}? The document itself does not change.`)) void writing.clear();
  };
  return <section id={WRITING_PANEL_ID} className="writing-panel" aria-label="Writing requirements" aria-busy={state.saving}
    onKeyDown={(event) => {
      if (event.key !== "Escape" || event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
      event.preventDefault();
      onClose();
    }}>
    <div className="writing-summary">
      <h3>Writing requirements</h3>
      <span className="writing-document" title={state.path ?? undefined}>{name}</span>
      <button type="button" className="writing-close" onClick={onClose}>Close</button>
    </div>
    <p className="writing-status" role="status">{state.saving ? "Saving…" : writingStatusText(state)}</p>
    {state.readIssue !== null && <p className="document-error">{state.readIssue}</p>}
    {view?.status === "damaged" && view.issue !== undefined && <p className="document-error">{view.issue}</p>}
    {state.issue !== null && !stale && <p className="document-error" role="alert">{state.issue}</p>}
    {draft === null ? view !== null && view.text !== null && <ul className="writing-items">
      {writingItems(view.text).map((item, index) => <li key={`${index}-${item}`}>
        <span>{item}</span>
        <button type="button" className="link-button" disabled={locked} aria-label={`Remove requirement ${index + 1}`}
          onClick={() => writing.edit(withoutWritingItem(view.text ?? "", index))}>Remove</button>
      </li>)}
    </ul> : <>
      {stale && <div className="writing-stale" role="alert">
        <p>The saved requirements changed after you started editing. Nothing was overwritten and your draft is kept. Compare them before you save.</p>
        <p><strong>Saved now</strong></p>
        <pre>{view?.text ?? "Nothing is saved."}</pre>
        <button type="button" disabled={locked} onClick={writing.rebase}>Continue with my draft</button>
      </div>}
      <label className="writing-draft">Requirements for {name}, one per line
        <textarea ref={inputRef} rows={6} value={draft.text} disabled={state.saving || view === null}
          onChange={(event) => writing.edit(event.target.value)} /></label>
      <p className="writing-note">Unsaved changes are not sent with messages.</p>
      {textIssue !== null && <p className="document-error">{textIssue}</p>}
    </>}
    <div className="action-row">
      {draft === null ? <>
        {view !== null && view.status !== "damaged" && <button ref={editRef} type="button" disabled={state.saving}
          onClick={() => writing.edit(view.text ?? "")}>{view.status === "none" ? "Write" : "Edit"}</button>}
        {view?.status === "changed" && <button type="button" disabled={locked} onClick={() => void writing.setEnabled(view.enabled ?? true)}>Save this version</button>}
        {view?.status === "saved" && <button type="button" disabled={locked} onClick={() => void writing.setEnabled(!view.enabled)}>{view.enabled ? "Pause" : "Resume"}</button>}
      </> : <>
        <button type="button" className="primary-button" disabled={locked || !canSaveDraft(state)} onClick={() => void writing.saveDraft()}>Save</button>
        <button type="button" disabled={state.saving} onClick={writing.cancel}>Cancel</button>
      </>}
      {clearable && <button type="button" disabled={locked} onClick={onClear}>Clear</button>}
      {state.readIssue !== null && <button type="button" disabled={locked} onClick={() => void writing.refresh()}>Read again</button>}
      <button type="button" disabled={locked || analysis === null} onClick={() => analysis?.()}
        title="Send the text in the editor, with unsaved changes, for analysis. Text in the message box goes along as your note. Nothing is changed or saved.">
        {view?.status === "saved" && view.enabled ? "Analyze again" : "Analyze document"}</button>
    </div>
  </section>;
}

/** Whether a turn carried requirements, with the exact text it sent. */
export function WritingSent({ submittedContext, localCommand }: { submittedContext?: SubmittedContext | null; localCommand: boolean }) {
  const text = writingSentWith({ submittedContext, localCommand });
  const tried = localCommand ? undefined : submittedContext?.writingAction?.requirements;
  return <>
    {text === null ? <p className="writing-sent">Writing requirements: not sent</p>
      : <details className="writing-sent"><summary>{submittedContext?.writingAction?.kind === "analyze"
        ? "Writing requirements: sent for comparison" : "Writing requirements: sent"}</summary><pre>{text}</pre></details>}
    {tried !== undefined && <details className="writing-sent"><summary>Requirements tried in this turn, not saved</summary><pre>{tried}</pre></details>}
  </>;
}

/** Says that an answer is a proposal or a sample, also after the conversation is reopened. */
export function WritingResultNote({ submittedContext }: { submittedContext?: SubmittedContext | null }) {
  const note = writingResultNote(submittedContext);
  return note === null ? null : <p className="writing-result-note">{note}</p>;
}
