// Reads and writes the open document's requirements, one request at a time.
import type { Api } from "../api.ts";
import type { WritingSpecDto } from "../protocol.ts";
import { workspaceError } from "./errors.ts";
import { INITIAL_WRITING_STATE, canAddToWriting, canSaveDraft, writingReducer, type WritingAction, type WritingState } from "./writing.ts";

export type WritingApi = Pick<Api, "documentGetWriting" | "documentSaveWriting" | "documentClearWriting">;

export interface WritingStore {
  getState: () => WritingState;
  subscribe: (listener: () => void) => () => void;
  /** Follow the open document; `ready` is false while the backend cannot answer. Reads when either changes. */
  follow: (path: string | null, ready: boolean) => void;
  /** Read the saved requirements again; also returns them, or null when they cannot be read. */
  refresh: () => Promise<WritingSpecDto | null>;
  edit: (text: string) => void;
  /** Append text to the draft for this document; nothing is saved. Returns whether it was added. */
  add: (path: string, text: string) => boolean;
  /** Save one more line after the saved ones, against the version shown now. Returns whether it was saved. */
  append: (line: string) => Promise<boolean>;
  cancel: () => void;
  /** Keep the draft and let it replace the version shown now. */
  rebase: () => void;
  saveDraft: () => Promise<void>;
  /** Save the shown text again with this setting; also adopts text that was changed outside. */
  setEnabled: (enabled: boolean) => Promise<void>;
  clear: () => Promise<void>;
}

export function createWritingStore(api: WritingApi): WritingStore {
  let state = INITIAL_WRITING_STATE;
  let ready = false;
  let sequence = 0;
  const listeners = new Set<() => void>();
  const dispatch = (action: WritingAction) => {
    const next = writingReducer(state, action);
    if (next === state) return;
    state = next;
    for (const listener of listeners) listener();
  };

  const read = async (path: string): Promise<WritingSpecDto | null> => {
    const request = ++sequence;
    dispatch({ type: "read-started", path, request });
    try {
      const view = await api.documentGetWriting({ path });
      dispatch({ type: "received", request, view, written: null });
      return view;
    } catch (error) {
      dispatch({ type: "failed", request, message: workspaceError(error).message });
      return null;
    }
  };
  const refresh = async () => state.path === null || !ready || state.saving ? null : read(state.path);

  const write = async (written: "draft" | "other", send: (path: string) => Promise<WritingSpecDto>) => {
    const { path } = state;
    if (path === null || !ready || state.saving) return;
    const request = ++sequence;
    dispatch({ type: "write-started", path, request });
    try {
      dispatch({ type: "received", request, view: await send(path), written });
    } catch (error) {
      dispatch({ type: "failed", request, message: `${workspaceError(error).message} Nothing you typed was lost.` });
      // Show what is saved now, so the author can compare before trying again.
      if (state.path === path) await refresh();
    }
  };

  return {
    getState: () => state,
    subscribe: (listener) => { listeners.add(listener); return () => { listeners.delete(listener); }; },
    follow: (path, nextReady) => {
      const changed = path !== state.path || nextReady !== ready;
      ready = nextReady;
      dispatch({ type: "document-changed", path, request: ++sequence });
      if (changed) void refresh();
    },
    refresh,
    edit: (text) => dispatch({ type: "edited", text }),
    add: (path, text) => {
      const before = state.added;
      dispatch({ type: "added", path, text });
      return state.added !== before;
    },
    append: async (line) => {
      const { path, view, draft } = state;
      if (!canAddToWriting(state, path) || view === null || view.status === "changed" || draft !== null) return false;
      const text = `${view.text ?? ""}`.trimEnd(), { version } = view, enabled = view.enabled ?? true;
      let saved = false;
      await write("other", async (target) => {
        const next = await api.documentSaveWriting({ path: target, text: `${text}${text === "" ? "" : "\n"}${line}`, enabled, expectedVersion: version });
        saved = true;
        return next;
      });
      return saved;
    },
    cancel: () => dispatch({ type: "cancelled" }),
    rebase: () => dispatch({ type: "rebased" }),
    saveDraft: async () => {
      const { draft, view } = state;
      if (draft === null || view === null || !canSaveDraft(state)) return;
      await write("draft", (path) => api.documentSaveWriting({
        path, text: draft.text, enabled: view.enabled ?? true, expectedVersion: draft.baseVersion,
      }));
    },
    setEnabled: async (enabled) => {
      const { view } = state;
      if (view === null || view.text === null) return;
      const { text, version } = view;
      await write("other", (path) => api.documentSaveWriting({ path, text, enabled, expectedVersion: version }));
    },
    clear: async () => {
      const version = state.view?.version ?? null;
      if (version === null) return;
      await write("other", (path) => api.documentClearWriting({ path, expectedVersion: version }));
    },
  };
}
