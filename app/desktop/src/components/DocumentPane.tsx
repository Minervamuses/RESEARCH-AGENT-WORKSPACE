import { useRef, type ComponentProps, type RefObject } from "react";

import type { BibliographyEntryDto } from "../citations.ts";
import type { DocumentContextDto } from "../protocol.ts";
import type { DocumentConflict } from "../lib/documents.ts";
import { focusLeftContainer } from "../lib/interaction.ts";
import type { EditorOutlineHandle } from "../lib/outline/tracking.ts";
import { CitationPanel } from "../CitationPanel.tsx";
import { DocumentEditor } from "../DocumentEditor.tsx";
import type { AnnotationControls } from "./Annotation.tsx";
import type { WritingState } from "../lib/writing.ts";
import type { WritingStore } from "../lib/writingStore.ts";
import { WRITING_PANEL_ID, WritingPanel } from "./WritingPanel.tsx";

/** The open document's writing requirements; the owner keeps `open` so other parts can show the panel. */
export interface DocumentWriting {
  state: WritingState; store: WritingStore; open: boolean; disabled: boolean; onOpenChange: (open: boolean) => void;
  /** Ask for an analysis of the open document, or null while that is not possible. */
  onAnalyze: (() => void) | null;
}

function DocumentHeader({ path, dirty, busy, writing, writingToggleRef, openDisabled, saveDisabled, undoDisabled, onOpen, onSave, onUndo }: {
  path: string | null; dirty: boolean; busy: boolean;
  writing: DocumentWriting | null; writingToggleRef: RefObject<HTMLButtonElement | null>;
  openDisabled: boolean; saveDisabled: boolean; undoDisabled: boolean;
  onOpen: () => void; onSave: () => void; onUndo: () => void;
}) {
  const activate = (event: React.MouseEvent<HTMLButtonElement>, action: () => void) => {
    const menu = event.currentTarget.closest("details");
    if (menu !== null) {
      menu.open = false;
      menu.querySelector("summary")?.focus();
    }
    action();
  };
  return <header className="document-header">
    <span className="document-name" title={path ?? undefined}>{path?.split("/").at(-1) ?? "No source file"}</span>
    {dirty && <span className="document-dirty" role="status" aria-label="Unsaved changes" title="Unsaved changes">●</span>}
    {busy && <span className="document-busy" role="status">Working…</span>}
    {writing !== null && <button ref={writingToggleRef} type="button" className="writing-toggle" aria-expanded={writing.open}
      aria-controls={writing.open ? WRITING_PANEL_ID : undefined} onClick={() => writing.onOpenChange(!writing.open)}>
      Writing{writing.state.draft !== null && " · unsaved"}</button>}
    <details className="document-menu" onKeyDown={(event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.currentTarget.open = false;
        event.currentTarget.querySelector("summary")?.focus();
      }
    }} onBlur={(event) => {
      if (focusLeftContainer(event.currentTarget, event.relatedTarget as Node | null)) event.currentTarget.open = false;
    }}>
      <summary aria-label="Document actions" title="Document actions">•••</summary>
      <div className="document-menu-actions">
        <button type="button" disabled={openDisabled} onClick={(event) => activate(event, onOpen)}>Open file…</button>
        <button type="button" disabled={saveDisabled} onClick={(event) => activate(event, onSave)}>Save <kbd>Ctrl+S</kbd></button>
        <button type="button" disabled={undoDisabled} onClick={(event) => activate(event, onUndo)}>Undo last Agent edit</button>
      </div>
    </details>
  </header>;
}

type CitationProps = Pick<ComponentProps<typeof CitationPanel>, "refreshToken" | "api" | "contextPayload" | "onEntries" | "requestAdd" | "writesDisabled" | "runWrite">;

function DocumentConflictPanel({ conflict, document, busy, onResolve }: {
  conflict: DocumentConflict; document: DocumentContextDto | null; busy: boolean;
  onResolve: (resolution: "keep" | "use" | "cancel") => void;
}) {
  return <section className="document-conflict" aria-label="Document version conflict">
    <h3>{conflict.result.status === "failed" ? "Save failed" : "Choose a document version"}</h3>
    <p>Keeping the editor or cancelling leaves disk unchanged. Using the candidate replaces this file after checking its version again.</p>
    <div className="conflict-versions">
      <details><summary>Original source</summary><pre>{conflict.base.sourceText}</pre></details>
      <details><summary>Current editor</summary><pre>{document?.sourceText}</pre></details>
      <details><summary>Current disk</summary><pre>{conflict.result.currentDiskText ?? "Unavailable"}</pre></details>
      <details open><summary>Agent candidate / requested save</summary><pre>{conflict.result.candidateText ?? document?.sourceText}</pre></details>
    </div>
    <div className="action-row">
      <button type="button" disabled={busy} onClick={() => onResolve("keep")}>Keep editor</button>
      <button type="button" disabled={busy || conflict.result.expectedSnapshot === undefined} onClick={() => onResolve("use")}>Use candidate and save</button>
      <button type="button" disabled={busy} onClick={() => onResolve("cancel")}>Cancel</button>
    </div>
  </section>;
}

/** The source-document column: header menu, editor, citation panel and the version-conflict chooser. */
export function DocumentPane({ document, dirty, busy, notice, header, writing, editor, citation, conflict, onResolveConflict }: {
  document: DocumentContextDto | null; dirty: boolean; busy: boolean; notice: string | null;
  header: { openDisabled: boolean; saveDisabled: boolean; undoDisabled: boolean; onOpen: () => void; onSave: () => void; onUndo: () => void };
  /** `null` hides the entry (no document open). */
  writing: DocumentWriting | null;
  /** `onChange` also receives snapshots from the citation panel. */
  editor: {
    /** Changes with every load from disk; the editor then starts from that text. */
    loadId: number;
    onChange: (snapshot: DocumentContextDto) => void;
    annotationControls: AnnotationControls;
    onAddReference?: (snapshot: DocumentContextDto) => void;
    citationEntries: readonly BibliographyEntryDto[];
    onCursorLine?: (lineNumber: number) => void;
    onViewport?: (viewport: { topLine: number; scrollTop: number }) => void;
    onHandle?: (handle: EditorOutlineHandle | null) => void;
  };
  /** `null` hides the panel (no document open or backend not ready). */
  citation: CitationProps | null;
  conflict: DocumentConflict | null;
  onResolveConflict: (resolution: "keep" | "use" | "cancel") => void;
}) {
  const writingToggleRef = useRef<HTMLButtonElement>(null);
  return <section className="document-pane" aria-label="Source document workspace">
    <DocumentHeader path={document?.path ?? null} dirty={dirty} busy={busy} writing={writing} writingToggleRef={writingToggleRef} {...header} />
    {notice !== null && <p className="document-error" role="status">{notice}</p>}
    {writing !== null && writing.open && <WritingPanel state={writing.state} writing={writing.store} disabled={writing.disabled}
      analysis={writing.onAnalyze} onClose={() => { writing.onOpenChange(false); writingToggleRef.current?.focus(); }} />}
    <DocumentEditor key={editor.loadId} value={document} onChange={editor.onChange} annotationControls={editor.annotationControls}
      onAddReference={editor.onAddReference} onSave={header.onSave} saveDisabled={busy} citationEntries={editor.citationEntries}
      onCursorLine={editor.onCursorLine} onViewport={editor.onViewport} onHandle={editor.onHandle} />
    {document !== null && citation !== null && <CitationPanel key={`${document.rootPath}\0${document.path}`} document={document} onSelect={editor.onChange} {...citation} />}
    {conflict !== null && <DocumentConflictPanel conflict={conflict} document={document} busy={busy} onResolve={onResolveConflict} />}
  </section>;
}
