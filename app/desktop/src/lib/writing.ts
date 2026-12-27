// Writing requirements saved for one document: panel state, the text of single
// requirements, and what a turn may carry. The backend owns the saved copy.
import type { SubmittedContext, WritingSpecDto } from "../protocol.ts";

export const MAX_WRITING_BYTES = 32_768;

/** Unsaved text, and the saved version it was started from. */
export interface WritingDraft { text: string; baseVersion: string | null }

export interface WritingState {
  /** The open document; answers about any other document are ignored. */
  path: string | null;
  /** The latest request; answers to earlier ones are ignored. */
  request: number;
  /** Null until the first answer, and while the requirements cannot be read. */
  view: WritingSpecDto | null;
  readIssue: string | null;
  draft: WritingDraft | null;
  saving: boolean;
  /** Why the last save or clear failed. */
  issue: string | null;
  /** Counts texts added from the conversation, so the panel can show the newest one. */
  added: number;
}

export type WritingAction =
  | { type: "document-changed"; path: string | null; request: number }
  | { type: "read-started"; path: string; request: number }
  | { type: "write-started"; path: string; request: number }
  | { type: "received"; request: number; view: WritingSpecDto; written: "draft" | "other" | null }
  | { type: "failed"; request: number; message: string }
  | { type: "edited"; text: string }
  | { type: "added"; path: string; text: string }
  | { type: "rebased" }
  | { type: "cancelled" };

export const INITIAL_WRITING_STATE: WritingState = {
  path: null, request: 0, view: null, readIssue: null, draft: null, saving: false, issue: null, added: 0,
};

export function writingReducer(state: WritingState, action: WritingAction): WritingState {
  switch (action.type) {
    case "document-changed":
      // A request sent for the previous document must not answer for this one.
      return action.path === state.path ? state : { ...INITIAL_WRITING_STATE, path: action.path, request: action.request };
    case "read-started":
      return action.path !== state.path || state.saving ? state : { ...state, request: action.request };
    case "write-started":
      return action.path !== state.path || state.saving ? state : { ...state, request: action.request, saving: true, issue: null };
    case "received":
      if (action.request !== state.request || action.view.path !== state.path) return state;
      return {
        ...state, view: action.view, readIssue: null, saving: false,
        ...(action.written === null ? {} : { issue: null }),
        ...(action.written === "draft" ? { draft: null }
          // Pausing or clearing under an open draft: the draft now follows that version.
          : action.written === "other" && state.draft !== null ? { draft: { ...state.draft, baseVersion: action.view.version } } : {}),
      };
    case "failed":
      if (action.request !== state.request) return state;
      return state.saving ? { ...state, saving: false, issue: action.message } : { ...state, view: null, readIssue: action.message };
    case "edited":
      if (state.view === null || state.saving) return state;
      return { ...state, draft: { text: action.text, baseVersion: state.draft === null ? state.view.version : state.draft.baseVersion } };
    case "added": {
      if (!canAddToWriting(state, action.path) || action.text.trim() === "") return state;
      const current = (state.draft?.text ?? state.view?.text ?? "").trimEnd();
      return {
        ...state, added: state.added + 1,
        draft: { text: `${current}${current === "" ? "" : "\n"}${action.text.trim()}`, baseVersion: state.draft === null ? state.view?.version ?? null : state.draft.baseVersion },
      };
    }
    case "rebased":
      return state.view === null || state.draft === null ? state : { ...state, issue: null, draft: { ...state.draft, baseVersion: state.view.version } };
    case "cancelled":
      return state.saving ? state : { ...state, draft: null, issue: null };
  }
}

/** The saved requirements changed after this draft was started; saving needs the author's decision. */
export function draftIsStale(state: WritingState): boolean {
  return state.draft !== null && state.view !== null && state.draft.baseVersion !== state.view.version;
}

/** Text can be added to this document's requirements: they were read and can be saved again. */
export function canAddToWriting(state: WritingState, path: string | null): boolean {
  return path !== null && state.path === path && state.view !== null && state.view.status !== "damaged" && !state.saving;
}

/** Why this text cannot be saved, or null. */
export function writingTextIssue(text: string): string | null {
  return new TextEncoder().encode(text).byteLength > MAX_WRITING_BYTES ? "These requirements are too long to save. Shorten them first." : null;
}

export function canSaveDraft(state: WritingState): boolean {
  return state.draft !== null && state.view !== null && !state.saving && !draftIsStale(state) && state.view.status !== "damaged" &&
    state.draft.text.trim() !== "" && writingTextIssue(state.draft.text) === null;
}

/** One requirement per line; an indented line continues the one above it. */
export function writingItems(text: string): string[] {
  const items: string[] = [];
  for (const line of text.split(/\r\n|\r|\n/)) {
    if (line.trim() === "") continue;
    if (items.length > 0 && /^\s/.test(line)) items[items.length - 1] += `\n${line}`;
    else items.push(line);
  }
  return items;
}

export function withoutWritingItem(text: string, index: number): string {
  return writingItems(text).filter((_, position) => position !== index).join("\n");
}

/** What the panel says about the saved requirements and the next message. */
export function writingStatusText(state: WritingState): string {
  if (state.readIssue !== null) return "Cannot be read. New messages are sent without requirements.";
  if (state.view === null) return "Reading…";
  switch (state.view.status) {
    case "none": return "Nothing saved for this document.";
    case "saved": return state.view.enabled ? "In use: sent with each new message." : "Paused: kept here, not sent.";
    case "changed": return "Changed outside Writing. Not sent until you save them again.";
    case "damaged": return "The saved record is damaged and is not sent. Clear it to start again.";
  }
}

/**
 * The part of a document's requirements a new turn sends: the author's saved
 * text while it is enabled. Requirements changed outside Writing, damaged or
 * paused ones are left out, and the turn says so.
 */
export function writingForSubmission(spec: WritingSpecDto | null): SubmittedContext["writingSpec"] {
  if (spec === null || spec.status !== "saved" || spec.enabled !== true || spec.text === null || spec.version === null) {
    return undefined;
  }
  return { path: spec.path, version: spec.version, text: spec.text };
}

/**
 * The requirements a finished turn really sent, from its own record. A local
 * command keeps its submission but never reaches the model, so it sent none.
 */
export function writingSentWith(turn: { submittedContext?: SubmittedContext | null; localCommand: boolean }): string | null {
  return turn.localCommand ? null : turn.submittedContext?.writingSpec?.text ?? null;
}
