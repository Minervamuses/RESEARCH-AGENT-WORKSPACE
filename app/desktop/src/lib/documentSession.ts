// The open document: what the editor shows, what the disk holds, and the one
// operation that may be reading or writing it.
import type { Api, TrackedCall } from "../api.ts";
import type { DocumentContextDto, DocumentResultDto, MethodParams, SubmittedContext } from "../protocol.ts";
import {
  advanceWorkingDocumentSources, documentContextPayload, documentOperationContext, planConflictResolution, planDocumentResult,
  submittedDocumentSource, type DocumentAction, type DocumentConflict, type WorkingDocumentSources,
} from "./documents.ts";
import { protocolMismatch, workspaceError } from "./errors.ts";
import { createStore, type Store } from "./store.ts";

export interface DocumentState {
  /** The text in the editor. */
  document: DocumentContextDto | null;
  /** The text last read from or written to disk. */
  baseline: DocumentContextDto | null;
  /** Counts opened files, so the editor starts over even for the same path. */
  loadId: number;
  /** Counts opened and saved files, so what depends on the file on disk is checked again. */
  diskChanges: number;
  busy: boolean;
  notice: string | null;
  conflict: DocumentConflict | null;
  /** The agent edit that Undo takes back. */
  lastAction: DocumentAction | null;
}

export function documentIsDirty({ document, baseline }: Pick<DocumentState, "document" | "baseline">): boolean {
  return document !== null && document.sourceText !== baseline?.sourceText;
}

export type ConflictChoice = "keep" | "use" | "cancel";

export interface CreatedDocument {
  path: string;
  /** Whether the editor shows it now. */
  opened: boolean;
  issue: string | null;
}

export interface DocumentSessionOptions {
  /** Whether the backend can take a document request now. */
  ready: () => boolean;
  /** A request that may ask for approval started or ended. */
  onRequest: (requestId: string, running: boolean) => void;
  /** Another file is about to be shown. */
  onShow: () => void;
}

export interface DocumentSession extends Store<DocumentState> {
  /** Open the file *pick* names, unless the author wants to stay. */
  open: (rootPath: string, pick: () => Promise<string | null>, mayLeave: (path: string) => boolean) => Promise<boolean>;
  edit: (document: DocumentContextDto) => void;
  /** Returns whether the disk now holds the text in the editor. */
  save: () => Promise<boolean>;
  apply: (action: DocumentAction) => Promise<void>;
  /** Take back the last agent edit. */
  undo: () => Promise<void>;
  resolveConflict: (choice: ConflictChoice) => Promise<void>;
  /** Create a file and show it if *mayShow* still agrees; null when a restart ended the request. */
  create: (attempt: MethodParams["document.create"], rootPath: string, mayShow: () => boolean) => Promise<CreatedDocument | null>;
  close: () => void;
  /** A turn was sent with these texts; its edits are placed in them. */
  beginTurn: (context: SubmittedContext) => void;
  /** The turn ended or is being stopped: it may not edit any more. */
  endTurn: () => void;
  /** Apply an edit the running turn proposed, after any operation before it, if *wanted* still holds. */
  propose: (edit: { turnId: string; callId: string; parentRequestId: string; referenceId?: string }, wanted: () => boolean) => Promise<void>;
  /** The text an approval of this turn is given for. */
  approvalContext: (turnId: string) => DocumentContextDto | undefined;
  /** Resolves when no operation is running. */
  settled: () => Promise<void>;
  /** The backend that ran the operation is gone. */
  interrupt: () => void;
}

type DocumentApi = Pick<Api, "documentOpen" | "documentSave" | "documentApplyTracked" | "documentCreateTracked">;

const CLOSED = { document: null, baseline: null, notice: null, conflict: null, lastAction: null };

export function createDocumentSession(api: DocumentApi, options: DocumentSessionOptions): DocumentSession {
  const store = createStore<DocumentState>({ ...CLOSED, loadId: 0, diskChanges: 0, busy: false });
  const { getState, update } = store;
  let running: { done: Promise<void> } | null = null;
  let applying: { turnId: string; context: DocumentContextDto } | null = null;
  let submitted: DocumentContextDto | null = null;
  let working: WorkingDocumentSources | null = null;

  /** Run one operation. A restart ends it: `current` turns false and its answer or error is dropped. */
  const run = async <T>(work: (current: () => boolean) => Promise<T | null>): Promise<T | null> => {
    let finish = () => {};
    const operation = { done: new Promise<void>((resolve) => { finish = resolve; }) };
    const current = () => running === operation;
    running = operation;
    update({ busy: true });
    try {
      return await work(current);
    } catch (error) {
      if (!current()) return null;
      throw error;
    } finally {
      if (current()) {
        running = null;
        applying = null;
        update({ busy: false });
      }
      finish();
    }
  };

  const withApproval = async <T>({ requestId, result }: TrackedCall<T>): Promise<T> => {
    options.onRequest(requestId, true);
    try {
      return await result;
    } finally {
      options.onRequest(requestId, false);
    }
  };

  const show = (document: DocumentContextDto) => {
    options.onShow();
    const { loadId, diskChanges } = getState();
    update({ ...CLOSED, document, baseline: { ...document }, loadId: loadId + 1, diskChanges: diskChanges + 1 });
  };

  const receive = (result: DocumentResultDto, captured: DocumentContextDto, action: DocumentAction | null) => {
    const plan = planDocumentResult(result, captured, getState().document, action, submitted);
    if (plan.kind === "ignore") return;
    if (plan.kind === "mismatch") throw protocolMismatch("The backend returned a document result for a different source.");
    if (plan.kind === "saved") {
      if (plan.advanceSources && action?.sourceSnapshot !== undefined) {
        working = advanceWorkingDocumentSources(working, action.sourceSnapshot, result);
      }
      update({
        baseline: plan.baseline, document: plan.document, notice: null, conflict: null, diskChanges: getState().diskChanges + 1,
        ...(plan.lastAction === null ? {} : { lastAction: plan.lastAction.set }),
      });
    } else {
      update({ notice: plan.notice, conflict: plan.kind === "cancelled" ? null : plan.conflict });
    }
  };

  const save = async (): Promise<boolean> => {
    const captured = getState().document;
    if (captured === null || running !== null || !options.ready()) return false;
    try {
      return await run(async (current) => {
        const result = await api.documentSave({ documentContext: documentContextPayload(captured) });
        if (!current()) return false;
        receive(result, captured, null);
        return result.status === "saved" && !documentIsDirty(getState());
      }) ?? false;
    } catch (error) {
      update({ notice: `${workspaceError(error).message} Your editor text is retained.` });
      return false;
    }
  };

  const apply = async (action: DocumentAction, resolution?: ConflictChoice, expectedSnapshot?: DocumentContextDto): Promise<void> => {
    const { document } = getState();
    if (document === null || running !== null || !options.ready()) return;
    const captured = documentOperationContext(document, action.sourceSnapshot);
    const { sourceSnapshot: _sourceSnapshot, ...request } = action;
    try {
      await run(async (current) => {
        applying = { turnId: action.turnId, context: captured };
        const result = await withApproval(api.documentApplyTracked({
          ...request, documentContext: documentContextPayload(captured),
          ...(resolution === undefined ? {} : { resolution }), ...(expectedSnapshot === undefined ? {} : { expectedSnapshot }),
        }));
        if (current()) receive(result, captured, action);
        return null;
      });
    } catch (error) {
      update({ notice: `${workspaceError(error).message} Your text is retained; check disk before retrying.` });
    }
  };

  return {
    getState,
    subscribe: store.subscribe,
    save,
    apply,
    edit: (document) => update({ document }),
    undo: async () => {
      const { lastAction } = getState();
      if (lastAction !== null) await apply({ turnId: lastAction.turnId, undoOfCallId: lastAction.callId });
    },
    open: async (rootPath, pick, mayLeave) => {
      if (running !== null) return false;
      try {
        return await run(async (current) => {
          const path = await pick();
          if (path === null || !current() || !mayLeave(path)) return false;
          const opened = await api.documentOpen({ path });
          if (!current()) return false;
          if (opened.rootPath !== rootPath) throw protocolMismatch("The backend opened a document from a different project.");
          show({ ...opened, rootPath, editorRevision: opened.editorRevision ?? 0 });
          return true;
        }) ?? false;
      } catch (error) {
        update({ notice: workspaceError(error).message });
        return false;
      }
    },
    create: async (attempt, rootPath, mayShow) => {
      if (running !== null) return null;
      const before = getState().document;
      return run(async (current) => {
        const { document, issue } = await withApproval(api.documentCreateTracked(attempt));
        if (!current()) return null;
        if (document.rootPath !== rootPath) throw protocolMismatch("The backend created a document in a different project.");
        // The author agreed to leave the document as it was then, not text typed while the approval was open.
        if (getState().document === before && mayShow()) show(document);
        return { path: document.path, opened: getState().document?.path === document.path, issue: issue ?? null };
      });
    },
    resolveConflict: async (choice) => {
      const { conflict, document } = getState();
      if (conflict === null) return;
      const plan = planConflictResolution(conflict, choice, document);
      if (plan.kind === "apply") await apply(plan.action, choice, plan.expectedSnapshot);
      else if (plan.kind === "editor-changed") update({ notice: plan.notice });
      else if (plan.kind === "dismiss") update({ conflict: null, notice: null });
      else if (plan.kind === "save-again" && document !== null) {
        update({ document: { ...document, diskFingerprint: plan.diskFingerprint } });
        await save();
      }
    },
    close: () => {
      submitted = null;
      update(CLOSED);
    },
    beginTurn: (context) => {
      submitted = submittedDocumentSource(context) ?? null;
      working = structuredClone({ documentContext: context.documentContext, references: context.references });
    },
    endTurn: () => { working = null; },
    propose: async ({ referenceId, ...edit }, wanted) => {
      while (running !== null) await running.done;
      if (!wanted()) return;
      try {
        await apply({ ...edit, sourceSnapshot: submittedDocumentSource(working, referenceId) });
      } catch (error) {
        update({ notice: workspaceError(error).message });
      }
    },
    approvalContext: (turnId) => {
      const { document } = getState();
      return document === null ? undefined
        : documentContextPayload(documentOperationContext(document, applying?.turnId === turnId ? applying.context : undefined));
    },
    settled: async () => { await running?.done; },
    interrupt: () => {
      running = applying = submitted = working = null;
      update({ busy: false });
    },
  };
}
