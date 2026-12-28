import {
  useCallback,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
  useSyncExternalStore,
  type CSSProperties,
} from "react";

import {
  BackendClientError,
  type BackendActionName,
  type BackendSnapshot,
  type SafeUiError,
  backendReducer,
  initialBackendState,
  normalizeUiError,
  parseBridgeEvent,
  planBackendSnapshotTransition,
  toBoundedDiagnostics,
} from "./backend.ts";
import {
  conversationInteractionState,
  lifecycleResultIsStale,
  stopScreenState,
  turnEventIsStale,
  conversationToRestore,
  commentedReferences,
  hasDraftRequest,
  conversationReducer,
  initialConversationState,
  latestRetryableTranscriptTurn,
  mergeConversationTurns,
  nextTurnSubmission,
  turnSubmissionText,
  ownsWorkspaceOperation,
  type WorkspaceOperationOwner,
  sameSelection,
  upsertLiveTurn,
  type ConversationAction,
  type ConversationSelection,
  type LiveTurn,
} from "./conversations.ts";
import type {
  DocumentContextDto,
  DocumentResultDto,
  PermissionMode,
  ProjectWorkspaceDto,
  ResearchReport,
  SessionListDto,
  SessionSummaryDto,
  SubmittedContext,
} from "./protocol.ts";
import type { AnnotationControls } from "./components/Annotation.tsx";
import { Transcript } from "./components/Transcript.tsx";
import { WritingProposalCard } from "./components/WritingProposalCard.tsx";
import type { BibliographyAddDto, BibliographyEntryDto } from "./citations.ts";
import { WritingSuggestionCard } from "./components/WritingSuggestionCard.tsx";
import { ApprovalDialog } from "./components/ApprovalDialog.tsx";
import { ActivityBar } from "./components/ActivityBar.tsx";
import { Composer, ComposerNotices } from "./components/Composer.tsx";
import { ColumnResizer, type ResizerKeyboardAction } from "./components/ColumnResizer.tsx";
import { ConversationMenu, DeleteConversationDialog, RenameConversationDialog } from "./components/ConversationDialogs.tsx";
import { DocumentPane } from "./components/DocumentPane.tsx";
import { OutlineView } from "./components/OutlineView.tsx";
import { phaseLabels } from "./components/phaseLabels.ts";
import { ProjectChooser } from "./components/ProjectChooser.tsx";
import { RuntimeDetails } from "./components/RuntimeDetails.tsx";
import { ResearchStatusView } from "./components/ResearchStatusView.tsx";
import { Sidebar } from "./components/Sidebar.tsx";
import {
  BackendReadyCard, HistoryNotice, LocalRequestState, PreparingState, RecoveryNotice, StoppedState, StopFailureNotice, TransitionState,
} from "./components/StatusNotices.tsx";
import { ExtensionPanel } from "./components/ExtensionPanel.tsx";
import { approvalExpiry, reconcilePermissionAck } from "./lib/approval.ts";
import {
  approvalToResolve,
  beginApprovalResolve,
  clearApproval,
  clearStaleApproval,
  dropApprovalOwner,
  finishApprovalRequest,
  forgetApprovalRequest,
  initialApprovalOwnerState,
  receiveApprovalEvent,
  registerApprovalRequest,
  type ApprovalOwnerState,
} from "./lib/approvalOwner.ts";
import { applyReducerOnce } from "./lib/reducerOnce.ts";
import {
  ACTIVITY_BAR_WIDTH,
  clearDocumentRatio,
  clearSidebarWidth,
  computeDraggedDocumentRatio,
  computeDraggedSidebarWidth,
  computeKeyboardDocumentRatio,
  computeKeyboardSidebarWidth,
  DEFAULT_DOCUMENT_RATIO,
  DEFAULT_SIDEBAR_WIDTH,
  documentSplitFrValues,
  MAX_DOCUMENT_RATIO,
  MAX_SIDEBAR_WIDTH,
  MIN_DOCUMENT_RATIO,
  MIN_SIDEBAR_WIDTH,
  readDocumentRatio,
  readSidebarWidth,
  RESIZER_WIDTH,
  writeDocumentRatio,
  writeSidebarWidth,
} from "./lib/layout.ts";
import { useDocumentOutline } from "./hooks/useDocumentOutline.ts";
import { useExtensions } from "./hooks/useExtensions.ts";
import {
  createOutlineTracker,
  emptyOutlineDocument,
  performOutlineClick,
  type EditorOutlineHandle,
  type OutlineNode,
  type OutlineTracker,
} from "./lib/outline/index.ts";
import {
  beginExtensionPreview,
  canPreviewExtensions,
  canRestartForExtensions,
  decideExtensionBinding,
  failExtensionApply,
  failExtensionFlow,
  planExtensionApply,
  receiveExtensionPreview,
  settleExtensionApply,
  type ExtensionBindingDecision,
} from "./lib/extensionFlow.ts";
import {
  checkSubmissionSize,
  composerSlashCommands,
  inlineSkillReferences,
  retrySettingsMatch,
  type SlashCatalogOwner,
} from "./lib/composer.ts";
import {
  advanceWorkingDocumentSources,
  backgroundDocumentContext,
  documentContextPayload,
  documentOperationContext,
  documentReference,
  submittedDocumentSource,
  planConflictResolution,
  planDocumentResult,
  type DocumentAction,
  type DocumentConflict,
  type WorkingDocumentSources,
} from "./lib/documents.ts";
import { protocolMismatch, workspaceError } from "./lib/errors.ts";
import { api, eventData, listenBackendEvents, listenCloseRequested } from "./api.ts";
import {
  INITIAL_SIDEBAR_VIEW_STATE,
  loadSelectedProjectHistory,
  mergeSessionItems,
  selectSidebarView,
  sidebarStateOnDocumentCleared,
  sidebarStateOnDocumentOpen,
  type SidebarSessionRow,
  type SidebarView,
  type SidebarViewState,
} from "./lib/sidebar.ts";
import {
  TRANSCRIPT_PAGE_SIZE,
  failureLifecycleLabel,
  fetchTranscriptPage,
  isPersistedTurnFailure,
  mergeTranscriptItems,
  selectConversationWithPreview,
  transcriptTailOffset,
  transcriptViewFrom,
  visibleMessageRange,
  type TranscriptView,
} from "./lib/transcript.ts";
import { closeQuestion, unsavedWork } from "./lib/unsaved.ts";
import { canAddToWriting, writingForSubmission } from "./lib/writing.ts";
import { createWritingStore } from "./lib/writingStore.ts";
import {
  WRITING_ACTION_TEXT, afterCreation, creationAttempt, draftAction, linesToAdd, proposalFromTurn, proposalUnusable, replacesWork,
  trialAction, type ProposalTarget,
  type WritingActionKind, type WritingProposal,
} from "./lib/writingProposal.ts";
import { acceptWritingSuggestion, suggestionFromTurn, type WritingSuggestion } from "./lib/writingSuggestion.ts";


function shutdownSummary(snapshot: BackendSnapshot | null): string | null {
  const report = snapshot?.lastShutdown;
  if (report === null || report === undefined) return null;
  if (report.kind === "not_running") return "The backend was already stopped.";
  if (report.kind === "forced") return "The backend was forced to stop.";
  return "The backend stopped gracefully.";
}

function newLogicalTurnId(): string {
  return globalThis.crypto.randomUUID().replaceAll("-", "").toLowerCase();
}


export default function App() {
  const [state, dispatch] = useReducer(backendReducer, initialBackendState);
  const [conversation, setConversation] = useState(initialConversationState);
  const [project, setProject] = useState<ProjectWorkspaceDto | null>(null);
  const [referenceIssue, setReferenceIssue] = useState<string | null>(null);
  const [chatSelection, setChatSelection] = useState<{
    owner: WorkspaceOperationOwner; projectId: string; sessionId: string; turnId: string; role: "user" | "assistant";
    visibleText: string; text: string; startUtf16: number; endUtf16: number; top: number; left: number;
  } | null>(null);
  const projectRef = useRef<ProjectWorkspaceDto | null>(null);
  const bindingGenerationRef = useRef<number | null>(null);
  const projectEpochRef = useRef(0);
  const resumeSelectionRef = useRef<ConversationSelection | null>(null);
  const resumeDraftRef = useRef<string | null>(null);
  // The backend generation whose automatic reselect already ran; a failed one waits for the author.
  const restoredGenerationRef = useRef<number | null>(null);
  const [chooserOpen, setChooserOpen] = useState(true);
  const [candidateRoot, setCandidateRoot] = useState("");
  const [candidateHistory, setCandidateHistory] = useState("");
  const [candidate, setCandidate] = useState<ProjectWorkspaceDto | null>(null);
  const [chooserIssue, setChooserIssue] = useState<string | null>(null);
  const [discardDraft, setDiscardDraft] = useState(false);
  const [dirtyChoice, setDirtyChoice] = useState<"save" | "discard">("save");
  const documentBaselineRef = useRef<DocumentContextDto | null>(null);
  const openedForResearch = useRef(new Set<string>());
  // The update runs beside other work, so it has its own owner instead of the workspace slot.
  const researchRequest = useRef<{ requestId: string } | null>(null);
  const [researchUpdating, setResearchUpdating] = useState(false);
  const [researchProgress, setResearchProgress] = useState<{ completed: number; total: number } | null>(null);
  const [researchReport, setResearchReport] = useState<ResearchReport | null>(null);
  const [researchIssue, setResearchIssue] = useState<string | null>(null);
  const [sessionList, setSessionList] = useState<SessionListDto | null>(null);
  const [conversationMenu, setConversationMenu] = useState<{ projectId: string; session: SidebarSessionRow; left: number; top: number } | null>(null);
  const [renameDialog, setRenameDialog] = useState<{ projectId: string; sessionId: string; title: string; issue: string | null; owner: WorkspaceOperationOwner } | null>(null);
  const [deleteDialog, setDeleteDialog] = useState<{ projectId: string; sessionId: string; title: string; status: "stopping" | "deleting" | null; issue: string | null; owner: WorkspaceOperationOwner } | null>(null);
  const deleteOwnerRef = useRef<WorkspaceOperationOwner | null>(null);
  const conversationMenuRef = useRef<HTMLDivElement>(null);
  const conversationMenuReturnFocusRef = useRef<HTMLElement | null>(null);
  const [slashCatalogOwner, setSlashCatalogOwner] = useState<SlashCatalogOwner | null>(null);
  const [historyGeneration, setHistoryGenerationState] = useState<number | null>(null);
  const historyGenerationRef = useRef<number | null>(null);
  const setHistoryGeneration = useCallback((value: number | null) => {
    historyGenerationRef.current = value;
    setHistoryGenerationState(value);
  }, []);
  const [workspaceBusy, setWorkspaceBusy] = useState<string | null>(null);
  const [workspaceIssue, setWorkspaceIssue] = useState<SafeUiError | null>(null);
  const [transcript, setTranscript] = useState<TranscriptView | null>(null);
  const [selectionPreview, setSelectionPreview] = useState<{ title: string; transcript: TranscriptView } | null>(null);
  const [liveTurns, setLiveTurns] = useState<LiveTurn[]>([]);
  const [pendingUserText, setPendingUserText] = useState<string | null>(null);
  const [historyIssue, setHistoryIssue] = useState<string | null>(null);
  const {
    flow: extensionFlow,
    reset: resetExtensions,
    start: startExtensions,
    interrupt: interruptExtensions,
    markRestarting: markExtensionsRestarting,
    applyTransition: applyExtensionTransition,
    observeRevision: observeExtensionsRevision,
    update: updateExtensions,
    updateFor: updateExtensionsFor,
  } = useExtensions();
  const [approval, setApproval] = useState(() => initialApprovalOwnerState<WorkspaceOperationOwner>());
  const [documentValue, setDocumentValue] = useState<DocumentContextDto | null>(null);
  const documentRef = useRef<DocumentContextDto | null>(null);
  const [documentLoadId, setDocumentLoadId] = useState(0);
  const [rootPath, setRootPath] = useState("");
  const [documentBusy, setDocumentBusy] = useState(false);
  const documentBusyRef = useRef(false);
  const [documentNotice, setDocumentNotice] = useState<string | null>(null);
  const [documentConflict, setDocumentConflict] = useState<DocumentConflict | null>(null);
  const [lastDocumentAction, setLastDocumentAction] = useState<DocumentAction | null>(null);
  const documentRequestRef = useRef<{ requestId: string; turnId: string | null; context?: DocumentContextDto } | null>(null);
  const documentApplyPromiseRef = useRef<Promise<void> | null>(null);
  const workingDocumentSourcesRef = useRef<WorkingDocumentSources | null>(null);
  const submittedDocumentRef = useRef<DocumentContextDto | null>(null);
  const selectedSkillNamesRef = useRef(new Set<string>());
  useEffect(() => { selectedSkillNamesRef.current.clear(); }, [conversation.selected?.projectId, conversation.selected?.sessionId]);
  const updateDocument = useCallback((value: DocumentContextDto | null) => {
    documentRef.current = value;
    setDocumentValue(value);
  }, []);
  // Requirements are read again when a turn ends: the agent's tools can change files.
  const [writingStore] = useState(() => createWritingStore(api));
  const writing = useSyncExternalStore(writingStore.subscribe, writingStore.getState);
  const writingPath = documentValue?.path ?? null;
  const writingReady = project !== null && state.snapshot?.lifecycle === "ready" &&
    bindingGenerationRef.current === state.snapshot.generation && !conversationInteractionState(conversation).turnActive;
  useEffect(() => { writingStore.follow(writingPath, writingReady); }, [writingStore, writingPath, writingReady]);
  const selectedSessionId = conversation.selected?.sessionId ?? null;
  useEffect(() => { setWritingSuggestion(null); }, [writingPath, selectedSessionId]);
  const [writingOpen, setWritingOpen] = useState(false);
  // One proposal at a time, shown only in the conversation it came from.
  const [writingProposal, setWritingProposal] = useState<WritingProposal | null>(null);
  // One suggested requirement of the last turn; gone with the next message, document or conversation.
  const [writingSuggestion, setWritingSuggestion] = useState<WritingSuggestion | null>(null);
  const suggestedRef = useRef(new Set<string>());
  // Bumped after open, save, and applied operations so the citation panel re-checks.
  const [citationRefresh, setCitationRefresh] = useState(0);
  const [citationEntries, setCitationEntries] = useState<readonly BibliographyEntryDto[]>([]);
  const inFlight = useRef(false);
  const exclusiveOwnerRef = useRef<WorkspaceOperationOwner | null>(null);
  const historyLoading = useRef<WorkspaceOperationOwner | null>(null);
  const diagnosticsAttempt = useRef<number | null>(null);
  // Counts finished exclusive requests, so a load refused while one ran is tried again.
  const [exclusiveSettled, setExclusiveSettled] = useState(0);
  const generationRef = useRef(0);
  const conversationRef = useRef(conversation);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const transcriptRef = useRef<HTMLDivElement>(null);
  const transcriptEndRef = useRef<HTMLDivElement>(null);
  const workspaceOperation = useRef<WorkspaceOperationOwner | null>(null);
  const documentOperationRef = useRef<WorkspaceOperationOwner | null>(null);
  const frameOwnerRef = useRef<WorkspaceOperationOwner | null>(null);
  const turnOwnerRef = useRef<WorkspaceOperationOwner | null>(null);
  const stopPromiseRef = useRef<Promise<void> | null>(null);
  const turnSettlementPromiseRef = useRef<Promise<void> | null>(null);
  const approvalRef = useRef(approval);
  const pendingApproval = approval.pending;
  const approvalResolving = approval.resolving;

  const applyConversation = useCallback((action: ConversationAction) =>
    applyReducerOnce(conversationReducer, conversationRef, setConversation, action), []);

  /** All approval transitions go through lib/approvalOwner.ts; this publishes the result to the ref and to React. */
  const commitApproval = useCallback((next: ApprovalOwnerState<WorkspaceOperationOwner>) => {
    if (next === approvalRef.current) return;
    approvalRef.current = next;
    setApproval(next);
  }, []);

  const captureOwner = useCallback((label: string): WorkspaceOperationOwner => ({
    generation: generationRef.current, projectEpoch: projectEpochRef.current, token: Symbol(label),
  }), []);

  const ownsOperation = useCallback((owner: WorkspaceOperationOwner, current: WorkspaceOperationOwner | null) =>
    ownsWorkspaceOperation(owner, current, generationRef.current, projectEpochRef.current), []);

  /** Claim the single document operation slot and mark the editor busy. */
  const beginDocumentOperation = useCallback((label: string): WorkspaceOperationOwner => {
    const owner = captureOwner(label);
    documentOperationRef.current = owner;
    frameOwnerRef.current = null;
    documentBusyRef.current = true;
    setDocumentBusy(true);
    return owner;
  }, [captureOwner]);

  /** Release the slot if *owner* still holds it; returns whether it did. */
  const endDocumentOperation = useCallback((owner: WorkspaceOperationOwner): boolean => {
    if (!ownsOperation(owner, documentOperationRef.current)) return false;
    documentOperationRef.current = null;
    documentBusyRef.current = false;
    setDocumentBusy(false);
    return true;
  }, [ownsOperation]);

  /** Route an `approval.required` through the owner module; a newly shown approval resets the pending frame owner. */
  const acceptApproval = useCallback((generation: number, requestId: string, turnRequestId: string | null,
      data: Parameters<typeof receiveApprovalEvent>[1]["data"]) => {
    const result = receiveApprovalEvent(approvalRef.current, {
      generation, requestId, turnRequestId, data, now: Date.now(), owner: captureOwner("approval"),
    });
    if (!result.accepted) return;
    frameOwnerRef.current = null;
    commitApproval(result.state);
  }, [captureOwner, commitApproval]);

  const beginWorkspaceOperation = useCallback((label: string): WorkspaceOperationOwner | null => {
    if (workspaceOperation.current !== null || inFlight.current || documentBusyRef.current ||
        approvalRef.current.pending !== null || conversationRef.current.activeTurn !== null ||
        conversationRef.current.stopRequest !== null) return null;
    const owner = captureOwner(label);
    workspaceOperation.current = owner;
    turnOwnerRef.current = null;
    frameOwnerRef.current = null;
    setWorkspaceBusy(label);
    setWorkspaceIssue(null);
    setConversationMenu(null);
    return owner;
  }, [captureOwner]);

  const finishWorkspaceOperation = useCallback((owner: WorkspaceOperationOwner) => {
    if (!ownsOperation(owner, workspaceOperation.current)) return;
    workspaceOperation.current = null;
    setWorkspaceBusy(null);
  }, [ownsOperation]);

  const scheduleOwnedFrame = useCallback((owner: WorkspaceOperationOwner, update: () => void) => {
    frameOwnerRef.current = owner;
    requestAnimationFrame(() => {
      if (ownsOperation(owner, frameOwnerRef.current) &&
          (workspaceOperation.current === null || workspaceOperation.current.token === owner.token)) update();
    });
  }, [ownsOperation]);

  const invalidateOperations = useCallback(() => {
    workspaceOperation.current = null;
    documentOperationRef.current = null;
    researchRequest.current = null;
    setResearchUpdating(false);
    setResearchProgress(null);
    historyLoading.current = null;
    commitApproval(forgetApprovalRequest(dropApprovalOwner(approvalRef.current), "document"));
    frameOwnerRef.current = null;
    turnOwnerRef.current = null;
    documentRequestRef.current = null;
    documentApplyPromiseRef.current = null;
    workingDocumentSourcesRef.current = null;
    submittedDocumentRef.current = null;
    stopPromiseRef.current = null;
    turnSettlementPromiseRef.current = null;
    deleteOwnerRef.current = null;
    documentBusyRef.current = false;
    setDocumentBusy(false);
    setWorkspaceBusy(null);
    setConversationMenu(null);
    setRenameDialog(null);
    setDeleteDialog(null);
  }, [commitApproval]);

  useEffect(() => {
    if (conversationMenu !== null) conversationMenuRef.current?.focus();
  }, [conversationMenu]);

  const receiveDocumentResult = useCallback((result: DocumentResultDto, captured: DocumentContextDto, action: DocumentAction | null) => {
    const plan = planDocumentResult(result, captured, documentRef.current, action, submittedDocumentRef.current);
    if (plan.kind === "ignore") return;
    if (plan.kind === "mismatch") throw protocolMismatch("The backend returned a document result for a different source.");
    if (plan.kind === "saved") {
      setCitationRefresh((value) => value + 1);
      if (plan.advanceSources && action?.sourceSnapshot !== undefined) {
        workingDocumentSourcesRef.current = advanceWorkingDocumentSources(workingDocumentSourcesRef.current, action.sourceSnapshot, result);
      }
      documentBaselineRef.current = plan.baseline;
      updateDocument(plan.document);
      setDocumentNotice(null);
      setDocumentConflict(null);
      if (plan.lastAction !== null) setLastDocumentAction(plan.lastAction.set);
    } else if (plan.kind === "cancelled") {
      setDocumentNotice(plan.notice);
      setDocumentConflict(null);
    } else {
      setDocumentConflict(plan.conflict);
      setDocumentNotice(plan.notice);
    }
  }, [updateDocument]);

  const applyDocumentOperation = useCallback((action: DocumentAction, resolution?: "keep" | "use" | "cancel", expectedSnapshot?: DocumentContextDto): Promise<void> => {
    const current = documentRef.current;
    if (current === null || documentBusyRef.current || workspaceOperation.current !== null ||
        bindingGenerationRef.current !== generationRef.current) return Promise.resolve();
    const captured = documentOperationContext(current, action.sourceSnapshot);
    const pending = (async () => {
      const owner = beginDocumentOperation("document.apply");
      try {
        const { sourceSnapshot: _sourceSnapshot, ...requestAction } = action;
        const tracked = api.documentApplyTracked({
          ...requestAction, documentContext: documentContextPayload(captured), ...(resolution === undefined ? {} : { resolution }),
          ...(expectedSnapshot === undefined ? {} : { expectedSnapshot }),
        });
        documentRequestRef.current = { requestId: tracked.requestId, turnId: action.turnId, context: captured };
        commitApproval(registerApprovalRequest(approvalRef.current, "document", tracked.requestId));
        const result = await tracked.result;
        if (ownsOperation(owner, documentOperationRef.current)) receiveDocumentResult(result, captured, action);
      } catch (error) {
        if (ownsOperation(owner, documentOperationRef.current)) setDocumentNotice(workspaceError(error).message + " Your text is retained; check disk before retrying.");
      } finally {
        if (endDocumentOperation(owner)) {
          const requestId = documentRequestRef.current?.requestId;
          documentRequestRef.current = null;
          commitApproval(finishApprovalRequest(approvalRef.current, "document", requestId));
        }
      }
    })().finally(() => { if (documentApplyPromiseRef.current === pending) documentApplyPromiseRef.current = null; });
    documentApplyPromiseRef.current = pending;
    return pending;
  }, [beginDocumentOperation, commitApproval, endDocumentOperation, ownsOperation, receiveDocumentResult]);

  const requestCitationAdd = useCallback(async (identifier: string): Promise<BibliographyAddDto> => {
    const tracked = api.bibliographyAddTracked({ identifier });
    commitApproval(registerApprovalRequest(approvalRef.current, "citation", tracked.requestId));
    try {
      return await tracked.result;
    } finally {
      commitApproval(finishApprovalRequest(approvalRef.current, "citation", tracked.requestId));
    }
  }, [commitApproval]);

  /** Whether the author lets go of unsaved text before the editor shows another file. */
  const mayLeaveDocument = useCallback((path: string | null): boolean => {
    if (documentRef.current !== null && documentRef.current.sourceText !== documentBaselineRef.current?.sourceText &&
        !window.confirm("Discard unsaved document changes and open another file?")) return false;
    return writingStore.getState().draft === null || path === documentRef.current?.path ||
      window.confirm("Discard unsaved writing requirements and open another file?");
  }, [writingStore]);

  /** Make a file read from disk the open document. */
  const showDocument = useCallback((snapshot: DocumentContextDto) => {
    documentBaselineRef.current = { ...snapshot };
    setDocumentLoadId((value) => value + 1);
    updateDocument(snapshot);
    // A passage chosen while another document was open is not meant for this one.
    setChatSelection(null);
    document.getSelection()?.removeAllRanges();
    setSidebarViewState((prev) => sidebarStateOnDocumentOpen(prev));
    setCitationRefresh((value) => value + 1);
    setDocumentConflict(null);
    setLastDocumentAction(null);
    setDocumentNotice(null);
  }, [updateDocument]);

  /** Open the given file, or the one the author picks. */
  const openDocument = useCallback(async (known?: string): Promise<boolean> => {
    if (projectRef.current === null || bindingGenerationRef.current !== generationRef.current || workspaceOperation.current !== null ||
        conversationRef.current.activeTurn !== null || conversationRef.current.stopRequest !== null || documentBusyRef.current || approvalRef.current.pending !== null) return false;
    const owner = beginDocumentOperation("document.open");
    try {
      const path = known ?? await api.pickDocument(projectRef.current.rootPath);
      if (path === null || !ownsOperation(owner, documentOperationRef.current) || !mayLeaveDocument(path)) return false;
      const opened = await api.documentOpen({ path });
      if (!ownsOperation(owner, documentOperationRef.current)) return false;
      const openedRoot = opened.rootPath;
      if (openedRoot === undefined || openedRoot !== projectRef.current?.rootPath) throw protocolMismatch("The backend opened a document from a different project.");
      showDocument({ ...opened, rootPath: openedRoot, editorRevision: opened.editorRevision ?? 0 });
      return true;
    } catch (error) {
      if (ownsOperation(owner, documentOperationRef.current)) setDocumentNotice(workspaceError(error).message);
      return false;
    } finally {
      endDocumentOperation(owner);
    }
  }, [beginDocumentOperation, endDocumentOperation, mayLeaveDocument, ownsOperation, showDocument]);

  /**
   * Create the new document the author sees in the proposal, with its requirements, and open it.
   * Once the file exists this only saves requirements that are still missing, as confirmed then.
   */
  const createDocument = useCallback(async () => {
    const proposal = writingProposal, draft = proposal?.document ?? null;
    if (proposal === null || draft === null || projectRef.current === null || bindingGenerationRef.current !== generationRef.current ||
        workspaceOperation.current !== null || conversationRef.current.activeTurn !== null || conversationRef.current.stopRequest !== null ||
        documentBusyRef.current || approvalRef.current.pending !== null) return;
    const attempt = draft.createdPath !== null ? draft.attempt : creationAttempt(proposal, newLogicalTurnId);
    if (attempt === null || (draft.createdPath === null && !mayLeaveDocument(null))) return;
    const before = documentRef.current, requirementsBefore = writingStore.getState().draft;
    const owner = beginDocumentOperation("document.create");
    const attempted: WritingProposal = { ...proposal, document: { ...draft, attempt, issue: null } };
    setWritingProposal(attempted);
    const tracked = api.documentCreateTracked(attempt);
    documentRequestRef.current = { requestId: tracked.requestId, turnId: null };
    commitApproval(registerApprovalRequest(approvalRef.current, "document", tracked.requestId));
    try {
      const result = await tracked.result;
      if (!ownsOperation(owner, documentOperationRef.current)) return;
      if (result.document.rootPath !== projectRef.current?.rootPath) throw protocolMismatch("The backend created a document in a different project.");
      // The author agreed to leave the document as it was then, not text typed while the approval was open.
      if (draft.createdPath === null && documentRef.current === before && writingStore.getState().draft === requirementsBefore) {
        showDocument(result.document);
      }
      const opened = documentRef.current?.path === result.document.path;
      if (draft.createdPath !== null && opened) void writingStore.refresh();
      setWritingProposal(afterCreation(attempted, result.document.path, opened, result.issue ?? null));
    } catch (error) {
      if (ownsOperation(owner, documentOperationRef.current)) {
        setWritingProposal({ ...attempted, document: { ...draft, attempt, issue: workspaceError(error).message } });
      }
    } finally {
      if (endDocumentOperation(owner)) {
        documentRequestRef.current = null;
        commitApproval(finishApprovalRequest(approvalRef.current, "document", tracked.requestId));
      }
    }
  }, [beginDocumentOperation, commitApproval, endDocumentOperation, mayLeaveDocument, ownsOperation, showDocument, writingProposal, writingStore]);

  /** Open a created document that could not be shown at once. */
  const openCreatedDocument = useCallback(async () => {
    const path = writingProposal?.document?.createdPath ?? null;
    if (writingProposal === null || path === null || !await openDocument(path)) return;
    setWritingProposal(afterCreation(writingProposal, path, true, writingProposal.document?.issue ?? null));
  }, [openDocument, writingProposal]);

  const saveDocument = useCallback(async (parentOperation: WorkspaceOperationOwner | null = null) => {
    const captured = documentRef.current;
    if (captured === null || documentBusyRef.current || bindingGenerationRef.current !== generationRef.current ||
        (workspaceOperation.current !== null && workspaceOperation.current !== parentOperation)) return false;
    const owner = beginDocumentOperation("document.save");
    try {
      const result = await api.documentSave({ documentContext: documentContextPayload(captured) });
      if (!ownsOperation(owner, documentOperationRef.current)) return false;
      receiveDocumentResult(result, captured, null);
      return result.status === "saved" && documentRef.current?.sourceText === documentBaselineRef.current?.sourceText;
    } catch (error) {
      if (ownsOperation(owner, documentOperationRef.current)) setDocumentNotice(workspaceError(error).message + " Your editor text is retained.");
      return false;
    } finally {
      endDocumentOperation(owner);
    }
  }, [beginDocumentOperation, endDocumentOperation, ownsOperation, receiveDocumentResult]);

  const resolveDocumentConflict = useCallback(async (resolution: "keep" | "use" | "cancel") => {
    if (documentConflict === null) return;
    const plan = planConflictResolution(documentConflict, resolution, documentRef.current);
    if (plan.kind === "apply") {
      await applyDocumentOperation(plan.action, resolution, plan.expectedSnapshot);
    } else if (plan.kind === "no-document") {
      return;
    } else if (plan.kind === "editor-changed") {
      setDocumentNotice(plan.notice);
    } else if (plan.kind === "save-again") {
      const current = documentRef.current;
      if (current === null) return;
      updateDocument({ ...current, diskFingerprint: plan.diskFingerprint });
      await saveDocument();
    } else {
      setDocumentConflict(null);
      setDocumentNotice(null);
    }
  }, [documentConflict, applyDocumentOperation, saveDocument, updateDocument]);

  const applyBackendSnapshot = useCallback((
    snapshot: BackendSnapshot,
    completedAction?: "start" | "restart" | "shutdown",
  ) => {
    const transition = planBackendSnapshotTransition({
      currentGeneration: generationRef.current,
      historyGeneration: historyGenerationRef.current,
      hasProject: projectRef.current !== null,
      selectedConversation: conversationRef.current.selected,
      resumeSelection: resumeSelectionRef.current,
      draft: conversationRef.current.draft,
      resumeDraft: resumeDraftRef.current,
      snapshot,
      completedAction,
    });
    if (!transition.accepted) return;
    if (transition.invalidateOperations) invalidateOperations();
    if (transition.captureResumeState) {
      resumeSelectionRef.current = transition.nextResumeSelection;
      resumeDraftRef.current = transition.nextResumeDraft;
      if (transition.clearBindingGeneration) bindingGenerationRef.current = null;
    }
    if (transition.clearTransientUi) {
      setSlashCatalogOwner(null);
      setSelectionPreview(null);
      commitApproval(clearApproval(approvalRef.current));
    }
    if (transition.resetStaleHistory) {
      workspaceOperation.current = null;
      setWorkspaceBusy(null);
      setWorkspaceIssue(null);
      setSessionList(null);
      setTranscript(null);
      setSelectionPreview(null);
      setLiveTurns([]);
      setPendingUserText(null);
      setHistoryIssue(null);
      commitApproval(clearApproval(approvalRef.current));
      setHistoryGeneration(null);
    }
    applyExtensionTransition(transition.extensionTransition);
    generationRef.current = transition.nextGeneration;
    applyConversation({ type: "backend-generation-changed", generation: transition.nextGeneration });
    dispatch({ type: "snapshot", snapshot });
    if (transition.completedAction !== null) {
      dispatch({ type: "action-completed", action: transition.completedAction });
    }
  }, [applyConversation, invalidateOperations, setHistoryGeneration]);

  useEffect(() => {
    let disposed = false;
    let removeListener: (() => void) | undefined;
    void (async () => {
      try {
        const unlisten = await listenBackendEvents((payload) => {
          if (disposed) return;
          try {
            const event = parseBridgeEvent(payload);
            if (event.type === "lifecycle") {
              applyBackendSnapshot(event.snapshot);
              return;
            }
            dispatch({ type: "protocol-event", message: event.message });
            const message = event.message;
            if (
              message.messageType === "event" &&
              !("requestId" in message) &&
              (message.event === "backend.crashed" || message.event === "backend.shutting_down")
            ) {
              commitApproval(clearApproval(approvalRef.current));
              interruptExtensions();
            }
            if (message.messageType !== "event" || !("requestId" in message)) return;
            if (message.requestId === researchRequest.current?.requestId) {
              const { stage, completed, total } = message.data;
              if (message.event === "stage.changed" && stage === "research" &&
                  typeof completed === "number" && typeof total === "number" && completed >= 0 && completed < total) {
                setResearchProgress({ completed, total });
              }
              return;
            }
            const active = conversationRef.current.activeTurn;
            const documentRequest = documentRequestRef.current;
            const citationRequest = approvalRef.current.citationRequestId;
            if (active === null && documentRequest === null && citationRequest === null) return;
            if (citationRequest !== null && message.requestId === citationRequest) {
              // bibliography.add runs outside a turn; its citation.save approval uses the shared approval UI.
              if (message.event === "approval.required") {
                acceptApproval(generationRef.current, message.requestId, null, eventData("approval.required", message.data));
              }
              return;
            }
            if (active === null && documentRequest === null) return;
            const generation = generationRef.current;
            if (turnEventIsStale(active, generation, projectEpochRef.current)) return;
            if (documentRequest !== null && (documentOperationRef.current === null || !ownsOperation(documentOperationRef.current, documentOperationRef.current))) return;
            if (message.event === "turn.accepted" && active !== null && turnOwnerRef.current !== null &&
                ownsOperation(turnOwnerRef.current, turnOwnerRef.current) && typeof message.data.sessionId === "string" && typeof message.data.turnId === "string") {
              applyConversation({ type: "turn-accepted", generation, projectEpoch: active.projectEpoch,
                projectId: active.projectId, sessionId: message.data.sessionId, turnId: message.data.turnId, requestId: message.requestId });
              return;
            }
            if (conversationRef.current.stopRequest !== null &&
                (message.event === "document.proposed" || message.event === "approval.required")) return;
            if (message.event === "document.proposed" && active !== null && message.requestId === active.requestId && message.data.turnId === active.turnId && typeof message.data.callId === "string") {
              const owner = turnOwnerRef.current;
              if (owner === null) return;
              const callId = message.data.callId;
              const referenceId = typeof message.data.referenceId === "string" ? message.data.referenceId : undefined;
              void (async () => {
                await documentApplyPromiseRef.current;
                const current = conversationRef.current.activeTurn;
                if (disposed || !ownsOperation(owner, turnOwnerRef.current) || current === null ||
                    current.requestId !== active.requestId || current.turnId !== active.turnId || current.sessionId !== active.sessionId ||
                    conversationRef.current.stopRequest !== null) return;
                const sourceSnapshot = submittedDocumentSource(workingDocumentSourcesRef.current, referenceId);
                await applyDocumentOperation({ turnId: current.turnId, callId, parentRequestId: current.requestId, sourceSnapshot });
              })().catch((error: unknown) => {
                if (ownsOperation(owner, turnOwnerRef.current)) setDocumentNotice(workspaceError(error).message);
              });
              return;
            }
            if (message.event === "approval.required") {
              acceptApproval(generation, message.requestId, active?.requestId ?? null, eventData("approval.required", message.data));
            } else if (active !== null && message.event === "stage.changed" && typeof message.data.stage === "string") {
              applyConversation({
                type: "activity-received",
                generation,
                projectEpoch: active.projectEpoch,
                requestId: message.requestId,
                sessionId: active.sessionId,
                activity: { kind: "stage", label: message.data.stage, status: null },
              });
            } else if (active !== null && message.event.startsWith("tool.") && typeof message.data.name === "string" && typeof message.data.status === "string") {
              applyConversation({
                type: "activity-received",
                generation,
                projectEpoch: active.projectEpoch,
                requestId: message.requestId,
                sessionId: active.sessionId,
                activity: { kind: "tool", label: message.data.name, status: message.data.status },
              });
            }
          } catch (error) {
            dispatch({ type: "action-failed", error: normalizeUiError(error, "protocol") });
          }
        });
        if (disposed) { unlisten(); return; }
        removeListener = unlisten;
        const snapshot = await api.initialize(() => {
          if (!disposed) dispatch({ type: "action-started", action: "start" });
        });
        if (!disposed) {
          applyBackendSnapshot(snapshot, "start");
        }
      } catch (error) {
        if (!disposed) dispatch({ type: "action-failed", error: workspaceError(error) });
      }
    })();
    return () => { disposed = true; removeListener?.(); };
  }, [acceptApproval, applyBackendSnapshot, applyConversation, applyDocumentOperation, commitApproval, invalidateOperations, ownsOperation]);

  const runExclusive = useCallback(async (action: BackendActionName, operation: (owner: WorkspaceOperationOwner) => Promise<void>) => {
    if (inFlight.current) return;
    const owner = captureOwner(action);
    exclusiveOwnerRef.current = owner;
    inFlight.current = true;
    dispatch({ type: "action-started", action });
    try { await operation(owner); }
    catch (error) {
      if (ownsOperation(owner, exclusiveOwnerRef.current)) dispatch({ type: "action-failed", error: workspaceError(error) });
    } finally {
      if (exclusiveOwnerRef.current?.token === owner.token) {
        exclusiveOwnerRef.current = null;
        inFlight.current = false;
        setExclusiveSettled((value) => value + 1);
      }
    }
  }, [captureOwner, ownsOperation]);

  const runLifecycle = useCallback((action: "start" | "restart" | "shutdown") => {
    const current = conversationRef.current;
    const stopRecovery = action === "restart" && current.stopRequest?.status === "failed" && current.activeTurn === null;
    if (workspaceOperation.current !== null || documentBusyRef.current || approvalRef.current.pending !== null ||
        current.activeTurn !== null || (current.stopRequest !== null && !stopRecovery)) return;
    setSlashCatalogOwner(null);
    if (action === "restart") {
      resumeSelectionRef.current = conversationRef.current.selected;
      resumeDraftRef.current = conversationRef.current.draft;
      bindingGenerationRef.current = null;
      markExtensionsRestarting();
    }
    const operation = action === "start" ? api.start : action === "restart" ? api.restart : api.shutdown;
    void runExclusive(action, async (owner) => {
      const snapshot = await operation();
      if (lifecycleResultIsStale({
        ownerToken: owner.token, currentOwnerToken: exclusiveOwnerRef.current?.token,
        ownerProjectEpoch: owner.projectEpoch, projectEpoch: projectEpochRef.current,
        snapshotGeneration: snapshot.generation, generation: generationRef.current,
      })) return;
      applyBackendSnapshot(snapshot, action);
    });
  }, [applyBackendSnapshot, runExclusive]);

  const loadDiagnostics = useCallback((force: boolean) => {
    const generation = state.snapshot?.generation;
    if (generation === undefined || (!force && diagnosticsAttempt.current === generation)) return;
    void runExclusive("diagnostics", async (owner) => {
      diagnosticsAttempt.current = generation;
      const data = await api.runtimeDiagnostics();
      if (!ownsOperation(owner, exclusiveOwnerRef.current)) return;
      dispatch({ type: "diagnostics-succeeded", diagnostics: toBoundedDiagnostics(data) });
    });
  }, [ownsOperation, runExclusive, state.snapshot?.generation]);

  useEffect(() => {
    if (state.phase === "backend-ready" && state.snapshot?.lifecycle === "ready" && state.diagnostics === null && state.activeAction === null) loadDiagnostics(false);
  }, [exclusiveSettled, loadDiagnostics, state.activeAction, state.diagnostics, state.phase, state.snapshot?.lifecycle]);

  const loadHistory = useCallback(async (generation: number) => {
    const currentProject = projectRef.current;
    if (currentProject === null || bindingGenerationRef.current !== generation || generation !== generationRef.current) return;
    const owner = captureOwner("project history");
    historyLoading.current = owner;
    const isCurrent = () => ownsOperation(owner, historyLoading.current);
    setWorkspaceIssue(null);
    try {
      const loaded = await loadSelectedProjectHistory(currentProject.projectId, api.sessionList, isCurrent);
      if (!isCurrent() || loaded === null) return;
      setSessionList(loaded);
      setHistoryGeneration(generation);
    } catch (error) {
      if (isCurrent()) {
        setHistoryGeneration(generation);
        setWorkspaceIssue(workspaceError(error));
      }
    } finally {
      if (isCurrent()) historyLoading.current = null;
    }
  }, [captureOwner, ownsOperation, setHistoryGeneration]);

  const renameConversation = useCallback(async () => {
    const target = renameDialog;
    if (target === null || !ownsOperation(target.owner, target.owner) ||
        projectRef.current?.projectId !== target.projectId || bindingGenerationRef.current !== generationRef.current ||
        state.snapshot?.lifecycle !== "ready" || state.activeAction !== null ||
        sessionList?.projectId !== target.projectId ||
        !sessionList.items.some((item) => item.sessionId === target.sessionId && item.status === "ready")) return;
    const title = target.title.trim();
    if (title.length === 0 || new TextEncoder().encode(title).length > 256) return;
    const operation = beginWorkspaceOperation("Renaming conversation");
    if (operation === null) return;
    const isCurrent = () => ownsOperation(operation, workspaceOperation.current);
    setRenameDialog({ ...target, issue: null });
    try {
      const result = await api.sessionRename({ projectId: target.projectId, sessionId: target.sessionId, title });
      if (!isCurrent()) return;
      historyLoading.current = null;
      setSessionList((list) => list === null || list.projectId !== target.projectId ? list : {
        ...list, items: list.items.map((item) => item.sessionId === target.sessionId ? { ...item, title: result.title } : item),
      });
      setRenameDialog(null);
      conversationMenuReturnFocusRef.current?.focus();
    } catch (error) {
      if (isCurrent()) setRenameDialog({ ...target, issue: workspaceError(error).message });
    } finally {
      finishWorkspaceOperation(operation);
    }
  }, [beginWorkspaceOperation, finishWorkspaceOperation, ownsOperation, renameDialog, sessionList, state.activeAction, state.snapshot?.lifecycle]);

  const loadResearchStatus = useCallback(async (trigger: "open" | "refresh") => {
    const projectId = projectRef.current?.projectId;
    if (!projectId || bindingGenerationRef.current !== generationRef.current) return;
    const epoch = projectEpochRef.current;
    const generation = generationRef.current;
    const sameProject = () => projectEpochRef.current === epoch && generationRef.current === generation;
    setResearchIssue(null);
    try {
      if (trigger === "open") {
        // Count successful opens across backend restarts, even if the automatic update fails.
        const firstOpen = !openedForResearch.current.has(projectId);
        openedForResearch.current.add(projectId);
        const saved = await api.researchStatusTracked({ projectId, refresh: false }).result;
        if (!sameProject()) return;
        setResearchReport(saved);
        if (!firstOpen || saved.pendingTurns === 0 || saved.edited) return;
      }
      if (researchRequest.current !== null) return;
      const update = api.researchStatusTracked({ projectId, refresh: true });
      const run = { requestId: update.requestId };
      researchRequest.current = run;
      setResearchUpdating(true);
      try {
        const report = await update.result;
        if (sameProject()) setResearchReport(report);
      } finally {
        if (researchRequest.current === run) {
          researchRequest.current = null;
          setResearchUpdating(false);
          setResearchProgress(null);
        }
      }
    } catch (error) {
      if (!sameProject()) return;
      setResearchIssue(workspaceError(error).message);
      // A failed update keeps the batches it finished.
      const saved = await api.researchStatusTracked({ projectId, refresh: false }).result.catch(() => null);
      if (saved !== null && sameProject()) setResearchReport(saved);
    }
  }, []);

  const cancelResearchUpdate = useCallback(() => {
    // The update itself answers with what it had saved.
    void api.researchCancel().catch((error: unknown) => setResearchIssue(workspaceError(error).message));
  }, []);

  const chooseProject = useCallback(async (action: "inspect" | "open" | "initialize", browse = false) => {
    if (conversationRef.current.activeTurn !== null || approvalRef.current.pending !== null ||
        documentBusyRef.current || documentConflict !== null) return;
    const operation = beginWorkspaceOperation(action === "inspect" ? "Inspecting project" : "Opening project");
    if (operation === null) return;
    const generation = operation.generation;
    const isCurrent = () => ownsOperation(operation, workspaceOperation.current);
    setChooserIssue(null);
    try {
      let selectedRoot = candidate?.rootPath ?? candidateRoot;
      if (browse) {
        const picked = await api.pickProject(selectedRoot || null);
        if (picked === null || !isCurrent()) return;
        selectedRoot = picked;
        setCandidateRoot(picked);
        setCandidate(null);
      }
      if (action !== "inspect") {
        if ((conversationRef.current.draft.length > 0 || conversationRef.current.draftReferences.length > 0 || writingStore.getState().draft !== null) && !discardDraft) {
          setChooserIssue("Confirm discarding the unsent draft, references and unsaved writing requirements, or cancel to keep them.");
          return;
        }
        if (documentRef.current !== null && documentRef.current.sourceText !== documentBaselineRef.current?.sourceText && dirtyChoice === "save") {
          const saved = await saveDocument(operation);
          if (!isCurrent()) return;
          if (!saved) {
            setChooserIssue("The document was not saved. Resolve the save issue before switching.");
            return;
          }
        }
      }
      if (!isCurrent()) return;
      if (action === "initialize" && candidate?.status === "needs_configuration" && candidateHistory !== candidate.historyDirectory) {
        setChooserIssue("Inspect the edited history location before initializing.");
        return;
      }
      const data = await api.workspaceSelect({
        rootPath: selectedRoot,
        action,
        ...(action === "inspect" && !browse && candidate?.status === "needs_configuration" ? { historyDirectory: candidateHistory } : {}),
        ...(action === "initialize" ? {
          historyDirectory: candidateHistory,
          expectedFingerprint: candidate?.researchFingerprint ?? null,
        } : {}),
      });
      if (!isCurrent()) return;
      if (data.status !== "opened") {
        setCandidate(data);
        setCandidateRoot(data.rootPath);
        setCandidateHistory(data.historyDirectory);
        return;
      }
      finishWorkspaceOperation(operation);
      projectEpochRef.current += 1;
      frameOwnerRef.current = null;
      projectRef.current = data;
      bindingGenerationRef.current = generation;
      setProject(data);
      setResearchReport(null);
      setResearchIssue(null);
      setRootPath(data.rootPath);
      applyConversation({ type: "project-opened", generation, projectEpoch: projectEpochRef.current });
      setHistoryGeneration(null);
      setSessionList(null);
      setSlashCatalogOwner(null);
      setTranscript(null);
      setSelectionPreview(null);
      setLiveTurns([]);
      setPendingUserText(null);
      setHistoryIssue(null);
      resetExtensions();
      commitApproval(clearApproval(approvalRef.current));
      updateDocument(null);
      setSidebarViewState((prev) => sidebarStateOnDocumentCleared(prev));
      documentBaselineRef.current = null;
      submittedDocumentRef.current = null;
      selectedSkillNamesRef.current.clear();
      resumeSelectionRef.current = null;
      resumeDraftRef.current = null;
      setDocumentConflict(null);
      setLastDocumentAction(null);
      setDocumentNotice(null);
      setWorkspaceIssue(null);
      setChooserOpen(false);
      setChatSelection(null);
      setReferenceIssue(null);
      setDiscardDraft(false);
      setDirtyChoice("save");
      void loadResearchStatus("open");
      await loadHistory(generation);
    } catch (error) {
      if (isCurrent()) {
        setChooserIssue(workspaceError(error).message);
      }
    } finally { finishWorkspaceOperation(operation); }
  }, [applyConversation, beginWorkspaceOperation, candidate, candidateHistory, candidateRoot, dirtyChoice, discardDraft, documentConflict, finishWorkspaceOperation, loadHistory, ownsOperation, loadResearchStatus, saveDocument, setHistoryGeneration, updateDocument]);

  const showProjectChooser = useCallback(() => {
    if (conversationRef.current.activeTurn !== null || conversationRef.current.stopRequest !== null || approvalRef.current.pending !== null ||
        documentBusyRef.current || workspaceOperation.current !== null || inFlight.current) return;
    if (documentConflict !== null) {
      setWorkspaceIssue({ code: "DOCUMENT_CONFLICT", message: "Resolve or cancel the document conflict before switching projects.", retryable: false, source: "business" });
      return;
    }
    setCandidate(null);
    setCandidateRoot(projectRef.current?.rootPath ?? "");
    setCandidateHistory("");
    setChooserIssue(null);
    setDiscardDraft(false);
    setDirtyChoice("save");
    setChooserOpen(true);
  }, [documentConflict]);

  const loadMoreSessions = useCallback(() => {
    const current = sessionList;
    if (current === null || !current.hasMore) return;
    const projectId = current.projectId;
    const operation = beginWorkspaceOperation("Loading more conversations");
    if (operation === null) return;
    const isCurrent = () => ownsOperation(operation, workspaceOperation.current);
    const offset = current.items.length;
    void (async () => {
      try {
        const data = await api.sessionList({ projectId, offset, limit: 50 });
        if (!isCurrent()) return;
        setSessionList((existing) => {
          if (existing === null || existing.projectId !== projectId || existing.items.length !== offset) return existing;
          const items = mergeSessionItems(existing.items, data.items);
          return { ...data, items, offset: 0, limit: items.length };
        });
      } catch (error) {
        if (isCurrent()) setWorkspaceIssue(workspaceError(error));
      } finally {
        finishWorkspaceOperation(operation);
      }
    })();
  }, [ownsOperation, beginWorkspaceOperation, finishWorkspaceOperation, sessionList]);

  useEffect(() => {
    const generation = state.snapshot?.generation;
    if (generation === undefined || state.snapshot?.lifecycle !== "ready" || state.diagnostics === null ||
        project === null || historyGeneration === generation || (historyLoading.current !== null && ownsOperation(historyLoading.current, historyLoading.current)) ||
        workspaceOperation.current !== null) return;
    if (bindingGenerationRef.current === generation) {
      void loadHistory(generation);
      return;
    }
    const operation = beginWorkspaceOperation("Reopening selected project");
    if (operation === null) return;
    const isCurrent = () => ownsOperation(operation, workspaceOperation.current);
    void api.workspaceSelect({ rootPath: project.rootPath, action: "open" }).then(async (opened) => {
      if (!isCurrent()) return;
      if (opened.status !== "opened" || opened.projectId !== project.projectId || opened.rootPath !== project.rootPath) {
        throw protocolMismatch("The selected project could not be restored. Open it explicitly to continue.");
      }
      finishWorkspaceOperation(operation);
      projectEpochRef.current += 1;
      frameOwnerRef.current = null;
      applyConversation({ type: "project-opened", generation, projectEpoch: projectEpochRef.current, preserveDraft: true });
      projectRef.current = opened;
      bindingGenerationRef.current = generation;
      setProject(opened);
      void loadResearchStatus("open");
      await loadHistory(generation);
    }).catch((error: unknown) => {
      if (!isCurrent()) return;
      setHistoryGeneration(generation);
      setChooserIssue(workspaceError(error).message);
      setCandidate(null);
      setCandidateRoot(project.rootPath);
      setChooserOpen(true);
    }).finally(() => finishWorkspaceOperation(operation));
  }, [applyConversation, beginWorkspaceOperation, historyGeneration, finishWorkspaceOperation, loadHistory, ownsOperation, project, loadResearchStatus, setHistoryGeneration, state.diagnostics, state.snapshot?.generation, state.snapshot?.lifecycle]);

  const focusComposer = useCallback((owner: WorkspaceOperationOwner = captureOwner("composer focus")) => {
    scheduleOwnedFrame(owner, () => composerRef.current?.focus());
  }, [captureOwner, scheduleOwnedFrame]);

  const addDocumentReference = useCallback((snapshot: DocumentContextDto) => {
    if (conversation.backendGeneration !== generationRef.current || conversation.projectEpoch !== projectEpochRef.current ||
        conversationRef.current.selected === null || !sameSelection(conversation.selected, conversationRef.current.selected) ||
        conversationRef.current.activeTurn !== null ||
        workspaceOperation.current !== null || snapshot.rootPath !== projectRef.current?.rootPath) return;
    const owner = captureOwner("document reference");
    try {
      applyConversation({ type: "reference-added", generation: owner.generation, projectEpoch: owner.projectEpoch, reference: documentReference(snapshot, newLogicalTurnId()) });
      setReferenceIssue(null);
    } catch (error) { setReferenceIssue(error instanceof Error ? error.message : "Could not capture the document selection."); }
  }, [applyConversation, captureOwner, conversation.backendGeneration, conversation.projectEpoch, conversation.selected]);

  const captureChatSelection = useCallback(() => {
    const selection = document.getSelection();
    if (selection === null || selection.isCollapsed || selection.rangeCount !== 1) { setChatSelection(null); return; }
    const range = selection.getRangeAt(0);
    const element = (node: Node) => node.nodeType === 1 ? node as Element : node.parentElement;
    const first = element(range.startContainer)?.closest<HTMLElement>("[data-reference-message]");
    const last = element(range.endContainer)?.closest<HTMLElement>("[data-reference-message]");
    if (first === undefined || first === null || last !== first) {
      setChatSelection(null);
      if (first !== undefined && first !== null || last !== undefined && last !== null) setReferenceIssue("Select text within one message at a time.");
      return;
    }
    const { projectId, sessionId, turnId, messageRole: role } = first.dataset;
    if (!first.isConnected || projectId === undefined || projectId !== projectRef.current?.projectId || sessionId === undefined || turnId === undefined ||
        (role !== "user" && role !== "assistant")) { setChatSelection(null); return; }
    const captured = visibleMessageRange(first, range.startContainer, range.startOffset, range.endContainer, range.endOffset);
    if (captured === null || captured.text.trim() === "") { setChatSelection(null); return; }
    const rect = range.getBoundingClientRect();
    setChatSelection({ ...captured, projectId, sessionId, turnId, role, owner: captureOwner("chat selection"),
      top: Math.min(window.innerHeight - 44, rect.bottom + 6), left: Math.max(8, Math.min(window.innerWidth - 180, rect.left)) });
    setReferenceIssue(null);
  }, [captureOwner]);

  useEffect(() => {
    document.addEventListener("selectionchange", captureChatSelection);
    return () => document.removeEventListener("selectionchange", captureChatSelection);
  }, [captureChatSelection]);

  const addChatReference = useCallback(async () => {
    const captured = chatSelection;
    const selected = conversationRef.current.selected;
    if (captured === null || selected === null || selected.projectId !== captured.projectId || selected.sessionId !== captured.sessionId ||
        captured.owner.generation !== generationRef.current || captured.owner.projectEpoch !== projectEpochRef.current) return;
    const owner = beginWorkspaceOperation("Adding chat reference");
    if (owner === null) return;
    try {
      const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(captured.visibleText));
      if (!ownsOperation(owner, workspaceOperation.current)) return;
      const messageFingerprint = Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join("");
      applyConversation({ type: "reference-added", generation: owner.generation, projectEpoch: owner.projectEpoch, reference: {
        referenceId: newLogicalTurnId(), kind: "chat", text: captured.text,
        chat: { projectId: captured.projectId, sessionId: captured.sessionId, turnId: captured.turnId, role: captured.role,
          messageFingerprint, startUtf16: captured.startUtf16, endUtf16: captured.endUtf16 },
      } });
      setChatSelection(null);
      setReferenceIssue(null);
      document.getSelection()?.removeAllRanges();
    } catch (error) {
      if (ownsOperation(owner, workspaceOperation.current)) setReferenceIssue(error instanceof Error ? error.message : "Could not capture the chat selection.");
    } finally { finishWorkspaceOperation(owner); }
  }, [applyConversation, beginWorkspaceOperation, chatSelection, finishWorkspaceOperation, ownsOperation]);

  /** Put the selected message text into the open document's requirement draft; the author saves it there. */
  const addChatToWriting = useCallback(() => {
    const captured = chatSelection;
    const selected = conversationRef.current.selected;
    const path = documentRef.current?.path;
    if (captured === null || path === undefined || selected === null || selected.projectId !== captured.projectId || selected.sessionId !== captured.sessionId ||
        captured.owner.generation !== generationRef.current || captured.owner.projectEpoch !== projectEpochRef.current ||
        !writingStore.add(path, captured.text)) return;
    setWritingOpen(true);
    setChatSelection(null);
    document.getSelection()?.removeAllRanges();
  }, [chatSelection, writingStore]);

  /** What is open right now, for deciding whether a proposal still fits it. */
  const proposalTarget = useCallback((): ProposalTarget => ({
    path: documentRef.current?.path ?? null, sourceText: documentRef.current?.sourceText ?? null,
    specVersion: writingStore.getState().view?.version ?? null,
  }), [writingStore]);

  /** Put the author's version of a proposal into the requirement draft of its document; the author saves it there. */
  const addProposalToWriting = useCallback(() => {
    const { path } = proposalTarget();
    if (writingProposal === null || path === null || proposalUnusable(writingProposal, proposalTarget()) !== null) return;
    const { draft, view } = writingStore.getState();
    const lines = linesToAdd(draft?.text ?? view?.text ?? "", writingProposal.text);
    if (lines !== "" && !writingStore.add(path, lines)) return;
    setWritingProposal({ ...writingProposal, keptText: writingProposal.text, open: false });
    setWritingOpen(true);
  }, [proposalTarget, writingProposal, writingStore]);

  /** Save the suggested requirement as the last line, or show Writing where the author has to decide. */
  const acceptSuggestion = useCallback(async () => {
    if (writingSuggestion === null) return;
    const outcome = await acceptWritingSuggestion(writingSuggestion, writingStore);
    if (outcome === "conflict" || outcome === "drafted") setWritingOpen(true);
    setWritingSuggestion((current) => current !== writingSuggestion ? current
      : outcome === "drafted" ? null : outcome === "conflict" ? current : { ...current, outcome });
  }, [writingStore, writingSuggestion]);

  const stopTurn = useCallback(() => {
    const current = conversationRef.current;
    if (inFlight.current || (current.stopRequest !== null && current.stopRequest.status !== "failed")) return;
    const target = current.stopRequest ?? current.activeTurn;
    if (target === null || current.backendGeneration !== generationRef.current || current.projectEpoch !== projectEpochRef.current) return;
    const generation = current.backendGeneration, projectEpoch = current.projectEpoch;
    const retryingStop = current.stopRequest?.status === "failed";
    const correlation = { generation, projectEpoch, projectId: target.projectId, sessionId: target.sessionId,
      requestId: target.requestId, turnId: target.turnId };
    applyConversation({ type: "stop-requested", generation, projectEpoch });
    workingDocumentSourcesRef.current = null;
    const pending = Promise.resolve().then(() => api.sessionStop({
      sessionId: target.sessionId, turnId: target.turnId, parentRequestId: target.requestId,
    })).then(async () => {
      const next = applyConversation({ type: "stop-succeeded", ...correlation });
      if (!retryingStop || next.stopRequest !== null || next.activeTurn !== null ||
          generation !== generationRef.current || projectEpoch !== projectEpochRef.current || !sameSelection(next.selected, target)) return;
      const operation = beginWorkspaceOperation("Refreshing saved conversation");
      if (operation === null) return;
      try {
        await loadHistory(generation);
        if (!ownsOperation(operation, workspaceOperation.current) || state.session?.sessionId !== target.sessionId) return;
        if (next.failure?.turnLifecycle?.accepted) {
          const data = await fetchTranscriptPage(target.projectId, target.sessionId,
            transcriptTailOffset(state.session.turnCount + 1), TRANSCRIPT_PAGE_SIZE, api.sessionTranscript);
          if (!ownsOperation(operation, workspaceOperation.current)) return;
          dispatch({ type: "session-created", session: { ...state.session, turnCount: data.total } });
          setTranscript(transcriptViewFrom(target.projectId, target.sessionId, data));
          setLiveTurns([]);
        }
        setPendingUserText(null);
      } catch (error: unknown) {
        if (ownsOperation(operation, workspaceOperation.current)) {
          setHistoryIssue(`The turn stopped, but its saved conversation could not be refreshed. ${workspaceError(error).message}`);
        }
      } finally { finishWorkspaceOperation(operation); }
    }).catch((error: unknown) => {
      applyConversation({ type: "stop-failed", ...correlation, message: workspaceError(error).message });
    }).finally(() => {
      if (stopPromiseRef.current === pending) stopPromiseRef.current = null;
    });
    stopPromiseRef.current = pending;
  }, [applyConversation, beginWorkspaceOperation, finishWorkspaceOperation, loadHistory, ownsOperation, state.session]);

  const deleteConversation = useCallback(async () => {
    const target = deleteDialog;
    if (target === null || deleteOwnerRef.current !== null || !ownsOperation(target.owner, target.owner) ||
        projectRef.current?.projectId !== target.projectId || bindingGenerationRef.current !== generationRef.current ||
        state.snapshot?.lifecycle !== "ready" || inFlight.current) return;
    const owner = target.owner;
    deleteOwnerRef.current = owner;
    const isCurrent = () => ownsOperation(owner, deleteOwnerRef.current);
    let operation: WorkspaceOperationOwner | null = null;
    setDeleteDialog({ ...target, issue: null, status: "stopping" });
    try {
      const settlement = turnSettlementPromiseRef.current;
      const running = conversationRef.current.stopRequest ?? conversationRef.current.activeTurn;
      if (running !== null) {
        if (!sameSelection(running, target)) throw new Error("Wait for the current conversation to finish before deleting another conversation.");
        stopTurn();
        await stopPromiseRef.current;
        if (!isCurrent()) return;
        if (conversationRef.current.stopRequest?.status === "failed") {
          throw new Error(conversationRef.current.stopRequest.error ?? "The conversation could not be stopped.");
        }
      }
      await settlement;
      if (!isCurrent()) return;
      await documentApplyPromiseRef.current;
      if (!isCurrent()) return;
      if (conversationRef.current.activeTurn !== null || conversationRef.current.stopRequest !== null) {
        throw new Error("The conversation has not finished stopping. Retry deletion after it stops.");
      }
      operation = beginWorkspaceOperation("Deleting conversation");
      if (operation === null) throw new Error("The workspace is still busy. Retry deletion when the current operation finishes.");
      setDeleteDialog({ ...target, issue: null, status: "deleting" });
      await api.sessionDelete({ projectId: target.projectId, sessionId: target.sessionId });
      if (!isCurrent() || !ownsOperation(operation, workspaceOperation.current)) return;
      historyLoading.current = null;
      const selectedDeleted = sameSelection(conversationRef.current.selected, target);
      setSessionList((list) => {
        if (list === null || list.projectId !== target.projectId) return list;
        const items = list.items.filter((item) => item.sessionId !== target.sessionId);
        return { ...list, items, total: Math.max(0, list.total - (list.items.length - items.length)) };
      });
      if (sameSelection(resumeSelectionRef.current, target)) {
        resumeSelectionRef.current = null;
        resumeDraftRef.current = null;
      }
      if (selectedDeleted) {
        applyConversation({ type: "conversation-deleted", generation: owner.generation, projectEpoch: owner.projectEpoch,
          projectId: target.projectId, sessionId: target.sessionId });
        dispatch({ type: "session-cleared", sessionId: target.sessionId });
        setSlashCatalogOwner(null);
        setTranscript(null);
        setSelectionPreview(null);
        setLiveTurns([]);
        setPendingUserText(null);
        setHistoryIssue(null);
        resetExtensions();
        setChatSelection(null);
        setReferenceIssue(null);
        submittedDocumentRef.current = null;
        workingDocumentSourcesRef.current = null;
      }
      await loadHistory(owner.generation);
      if (!isCurrent()) return;
      setDeleteDialog(null);
      scheduleOwnedFrame(operation, () => document.getElementById("main-workspace")?.focus());
    } catch (error) {
      if (isCurrent()) setDeleteDialog({ ...target, issue: workspaceError(error).message, status: null });
    } finally {
      if (operation !== null) finishWorkspaceOperation(operation);
      if (deleteOwnerRef.current === owner) deleteOwnerRef.current = null;
    }
  }, [applyConversation, beginWorkspaceOperation, deleteDialog, finishWorkspaceOperation, loadHistory, ownsOperation,
    scheduleOwnedFrame, state.snapshot?.lifecycle, stopTurn]);

  const resolvePendingApproval = useCallback((approved: boolean, expectedApprovalId?: string) => {
    const target = approvalToResolve(approvalRef.current, conversationRef.current.stopRequest !== null, expectedApprovalId);
    if (target === null) return;
    const { approval: resolving, owner } = target;
    const isCurrent = () => ownsOperation(owner, approvalRef.current.owner) &&
      approvalRef.current.pending?.approvalId === resolving.approvalId;
    commitApproval(beginApprovalResolve(approvalRef.current));
    void api.approvalResolve({
      approvalId: resolving.approvalId,
      parentRequestId: resolving.parentRequestId,
      turnId: resolving.turnId,
      approved,
      ...((resolving.operation === "document.apply" || resolving.operation === "document.undo") && documentRef.current !== null ? { documentContext: documentContextPayload(
        documentOperationContext(documentRef.current, documentRequestRef.current?.turnId === resolving.turnId ? documentRequestRef.current.context : undefined),
      ) } : {}),
    }).catch((error: unknown) => {
      if (isCurrent()) setWorkspaceIssue(workspaceError(error));
    }).finally(() => {
      if (!isCurrent()) return;
      commitApproval(clearApproval(approvalRef.current, true));
      focusComposer(owner);
    });
  }, [commitApproval, focusComposer, ownsOperation]);

  const returnApprovalFocus = useCallback(() => {
    const { pending, owner } = approvalRef.current;
    if (pending === null && owner !== null && ownsOperation(owner, owner)) focusComposer(owner);
  }, [focusComposer, ownsOperation]);

  useEffect(() => {
    if (pendingApproval === null) return;
    const expiry = approvalExpiry(pendingApproval.expiresAt, Date.now());
    if (expiry.kind === "expired") {
      resolvePendingApproval(false, pendingApproval.approvalId);
      return;
    }
    const timeout = window.setTimeout(() => resolvePendingApproval(false, pendingApproval.approvalId), expiry.delayMs);
    return () => window.clearTimeout(timeout);
  }, [pendingApproval, resolvePendingApproval]);

  useEffect(() => {
    if (pendingApproval === null) return;
    // Drop an approval only when no request that can raise one still owns it;
    // bibliography.add raises citation.save outside any turn or document operation.
    commitApproval(clearStaleApproval(approvalRef.current, conversation.activeTurn?.requestId ?? null));
  }, [commitApproval, conversation.activeTurn, pendingApproval]);

  const selectConversation = useCallback(async (projectId: string, session: SessionSummaryDto) => {
    if (conversationRef.current.activeTurn !== null || projectRef.current?.projectId !== projectId ||
        bindingGenerationRef.current !== generationRef.current || documentBusyRef.current || approvalRef.current.pending !== null) return;
    if (sameSelection(conversationRef.current.selected, { projectId, sessionId: session.sessionId })) {
      focusComposer();
      return;
    }
    const restoringSelection = resumeSelectionRef.current?.projectId === projectId && resumeSelectionRef.current.sessionId === session.sessionId;
    if (!restoringSelection && (conversationRef.current.draft.length > 0 || conversationRef.current.draftReferences.length > 0) &&
        !window.confirm("Discard the unsent draft and references and select this conversation?")) return;
    const operation = beginWorkspaceOperation("Selecting conversation");
    if (operation === null) return;
    if (restoringSelection) restoredGenerationRef.current = operation.generation;
    const previousSlashCatalogOwner = slashCatalogOwner;
    setSlashCatalogOwner(null);
    setSelectionPreview(null);
    const generation = operation.generation;
    const isCurrent = () => ownsOperation(operation, workspaceOperation.current);
    let selectionApplied = false;
    try {
      const transcriptData = await selectConversationWithPreview(projectId, session, {
        isCurrent,
        onPreview: (data) => {
          setSelectionPreview({ title: session.title, transcript: transcriptViewFrom(projectId, session.sessionId, data) });
          scheduleOwnedFrame(operation, () => transcriptEndRef.current?.scrollIntoView({ block: "end" }));
        },
        onSelected: (selected) => {
          setSlashCatalogOwner({ generation, projectId, sessionId: selected.sessionId });
          dispatch({ type: "session-created", session: selected });
          observeExtensionsRevision(selected.extensionRevision);
          applyConversation({ type: "conversation-selected", generation, projectEpoch: operation.projectEpoch, preserveDraft: restoringSelection, projectId, sessionId: session.sessionId });
          selectionApplied = true;
          setChatSelection(null);
          setReferenceIssue(null);
          if (!restoringSelection) {
            resumeDraftRef.current = null;
            resumeSelectionRef.current = null;
          }
          setHistoryIssue(null);
          setLiveTurns([]);
          setPendingUserText(null);
          setTranscript({ projectId, sessionId: session.sessionId, status: "unavailable", issue: "Loading saved transcript…", items: [], offset: 0, total: selected.turnCount, hasOlder: false });
        },
      }, api);
      if (transcriptData === null || !isCurrent()) return;
      setTranscript(transcriptViewFrom(projectId, session.sessionId, transcriptData));
      setSelectionPreview(null);
      const submitted = conversationRef.current.submittedTurn;
      const savedSubmission = submitted !== null && sameSelection(submitted, { projectId, sessionId: session.sessionId })
        ? transcriptData.items.find((turn) => turn.turnId === submitted.turnId) : undefined;
      if (savedSubmission !== undefined) {
        applyConversation({ type: "turn-acceptance-reconciled", generation, projectEpoch: operation.projectEpoch,
          projectId, sessionId: session.sessionId, turnId: savedSubmission.turnId, state: savedSubmission.state });
        resumeDraftRef.current = null;
        resumeSelectionRef.current = null;
      }
      const retryTarget = latestRetryableTranscriptTurn(restoringSelection && submitted !== null
        ? savedSubmission === undefined ? [] : [savedSubmission] : transcriptData.items);
      if (retryTarget !== null && resumeDraftRef.current === null) {
        applyConversation({
          type: "retry-target-restored",
          submittedContext: retryTarget.submittedContext ?? null,
          generation,
          projectEpoch: operation.projectEpoch,
          projectId,
          sessionId: session.sessionId,
          turnId: retryTarget.turnId,
          userText: retryTarget.userText,
          state: retryTarget.state,
          message: retryTarget.failureMessage ?? "The saved turn did not complete.",
          retryable: true,
        });
      }
      if (resumeDraftRef.current !== null) {
        applyConversation({ type: "draft-changed", draft: resumeDraftRef.current });
        resumeDraftRef.current = null;
        resumeSelectionRef.current = null;
      }
      scheduleOwnedFrame(operation, () => transcriptEndRef.current?.scrollIntoView({ block: "end" }));
      focusComposer(operation);
    } catch (error) {
      if (!isCurrent()) return;
      const safe = workspaceError(error);
      setSelectionPreview(null);
      if (selectionApplied) {
        setTranscript({ projectId, sessionId: session.sessionId, status: "unavailable", issue: safe.message, items: [], offset: 0, total: 0, hasOlder: false });
      } else {
        setSlashCatalogOwner(previousSlashCatalogOwner);
      }
      setWorkspaceIssue(safe);
      focusComposer(operation);
    } finally { finishWorkspaceOperation(operation); }
  }, [ownsOperation, scheduleOwnedFrame, applyConversation, beginWorkspaceOperation, finishWorkspaceOperation, focusComposer, slashCatalogOwner]);

  useEffect(() => {
    if (sessionList === null || conversation.selected !== null || workspaceBusy !== null ||
        restoredGenerationRef.current === generationRef.current) return;
    const summary = conversationToRestore(projectRef.current?.projectId ?? null, sessionList, resumeSelectionRef.current);
    if (summary !== null) void selectConversation(sessionList.projectId, summary);
  }, [conversation.selected, selectConversation, sessionList, workspaceBusy]);

  const activeProjectId = bindingGenerationRef.current === state.snapshot?.generation ? project?.projectId ?? null : null;

  const createSession = useCallback(() => {
    if (activeProjectId === null || conversationRef.current.activeTurn !== null || documentBusyRef.current || approvalRef.current.pending !== null) return;
    if (resumeDraftRef.current === null && (conversationRef.current.draft.length > 0 || conversationRef.current.draftReferences.length > 0) &&
        !window.confirm("Discard the unsent draft and references and create a new conversation?")) return;
    const operation = beginWorkspaceOperation("Creating conversation");
    if (operation === null) return;
    setSlashCatalogOwner(null);
    const generation = operation.generation;
    const isCurrent = () => ownsOperation(operation, workspaceOperation.current);
    void (async () => {
      try {
        const session = await api.sessionCreate({ projectId: activeProjectId });
        if (!isCurrent()) return;
        setSlashCatalogOwner({ generation, projectId: activeProjectId, sessionId: session.sessionId });
        dispatch({ type: "session-created", session });
        observeExtensionsRevision(session.extensionRevision);
        applyConversation({ type: "conversation-selected", generation, projectEpoch: operation.projectEpoch, preserveDraft: resumeDraftRef.current !== null, projectId: activeProjectId, sessionId: session.sessionId });
        if (resumeDraftRef.current !== null) {
          applyConversation({ type: "draft-changed", draft: resumeDraftRef.current });
          resumeDraftRef.current = null;
          resumeSelectionRef.current = null;
        }
        setChatSelection(null);
        setReferenceIssue(null);
        setTranscript({ projectId: activeProjectId, sessionId: session.sessionId, status: "ready", issue: null, items: [], offset: 0, total: 0, hasOlder: false });
        setLiveTurns([]);
        setPendingUserText(null);
        setHistoryIssue(null);
        focusComposer(operation);
      } catch (error) {
        if (!isCurrent()) return;
        setWorkspaceIssue(workspaceError(error));
        focusComposer(operation);
      } finally { finishWorkspaceOperation(operation); }
    })();
  }, [ownsOperation, activeProjectId, applyConversation, beginWorkspaceOperation, finishWorkspaceOperation, focusComposer]);

  const loadOlder = useCallback(() => {
    const current = transcript;
    if (current === null || current.offset <= 0) return;
    const operation = beginWorkspaceOperation("Loading older turns");
    if (operation === null) return;
    const isCurrent = () => ownsOperation(operation, workspaceOperation.current);
    const container = transcriptRef.current;
    const previousHeight = container?.scrollHeight ?? 0;
    const previousTop = container?.scrollTop ?? 0;
    const limit = Math.min(TRANSCRIPT_PAGE_SIZE, current.offset);
    const offset = current.offset - limit;
    void (async () => {
      try {
        const data = await fetchTranscriptPage(current.projectId, current.sessionId, offset, limit, api.sessionTranscript);
        if (!isCurrent()) return;
        setTranscript((value) => value === null || value.projectId !== current.projectId || value.sessionId !== current.sessionId ? value : { ...value, status: data.status, issue: data.issue, items: mergeTranscriptItems(data.items, value.items), offset: data.offset, total: data.total, hasOlder: data.status === "ready" && data.offset > 0 });
        scheduleOwnedFrame(operation, () => { if (container !== null) container.scrollTop = previousTop + container.scrollHeight - previousHeight; });
      } catch (error) {
        if (isCurrent()) setWorkspaceIssue(workspaceError(error));
      }
      finally { finishWorkspaceOperation(operation); }
    })();
  }, [ownsOperation, scheduleOwnedFrame, beginWorkspaceOperation, finishWorkspaceOperation, transcript]);

  const sendTurn = useCallback(async (writingAction?: SubmittedContext["writingAction"]) => {
    const selected = conversationRef.current.selected;
    const typed = turnSubmissionText(conversationRef.current);
    const submission = nextTurnSubmission(conversationRef.current, newLogicalTurnId);
    const draft = writingAction !== undefined && typed.length === 0 ? WRITING_ACTION_TEXT[writingAction.kind] : typed;
    const selectedProject = projectRef.current;
    const session = state.session;
    if (selected === null || selectedProject === null || session === null || (!submission.retry && draft.length === 0 && !hasDraftRequest(conversationRef.current)) ||
        conversationRef.current.activeTurn !== null || conversationRef.current.stopRequest !== null || workspaceOperation.current !== null || inFlight.current ||
        documentBusyRef.current || approvalRef.current.pending !== null || bindingGenerationRef.current !== generationRef.current ||
        selectedProject.projectId !== selected.projectId || writingStore.getState().saving) return;
    if (submission.retry && !retrySettingsMatch(conversationRef.current.submittedContext, session.permissionMode, session.thinkingMode)) {
      setReferenceIssue("The saved turn uses different Permission or Thinking settings. Send a new turn with the current settings, or restore those settings explicitly before retrying.");
      return;
    }
    const owner = beginWorkspaceOperation(submission.retry ? "Preparing saved retry" : "Preparing submission");
    if (owner === null) return;
    const generation = owner.generation;
    const isCurrent = () => ownsOperation(owner, turnOwnerRef.current) && sameSelection(conversationRef.current.selected, selected);
    const turnId = submission.turnId;
    const references = commentedReferences(conversationRef.current);
    // A new document is drafted without the open one, whose text and requirements are not meant for it.
    const background = writingAction?.kind === "draft" ? undefined : backgroundDocumentContext(documentRef.current);
    let submittedContext = submission.retry ? structuredClone(conversationRef.current.submittedContext) : null;
    let tracked;
    try {
      if (!submission.retry) {
        const inspected = await api.workspaceSelect({ rootPath: selectedProject.rootPath, action: "inspect" });
        if (!ownsOperation(owner, workspaceOperation.current)) return;
        if (inspected.status !== "ready" || inspected.projectId !== selectedProject.projectId ||
            inspected.rootPath !== selectedProject.rootPath || inspected.historyDirectory !== selectedProject.historyDirectory) {
          throw new Error("The project history configuration changed. Reopen the project before sending; your draft is retained.");
        }
        // Read at send time, so an outside change to the requirements is seen
        // here. Unreadable requirements never block writing.
        const writingSpec = background === undefined ? undefined
          : writingForSubmission(await writingStore.refresh());
        if (!ownsOperation(owner, workspaceOperation.current)) return;
        submittedContext = {
          projectId: selected.projectId, rootPath: selectedProject.rootPath,
          permissionMode: session.permissionMode, requestedThinkingMode: session.thinkingMode,
          skillReferences: inlineSkillReferences(draft, session.loadedSkills, selectedSkillNamesRef.current),
          projectRules: { text: inspected.rulesText, fingerprint: inspected.rulesFingerprint },
          ...(background === undefined ? {} : { documentContext: background }),
          ...(writingSpec === undefined ? {} : { writingSpec }),
          ...(writingAction === undefined ? {} : { writingAction }),
          references,
        };
      }
      checkSubmissionSize(draft, submittedContext);
      if (!ownsOperation(owner, workspaceOperation.current)) return;
      tracked = api.sessionTurnTracked({
        text: draft, turnId, retry: submission.retry,
        ...(submittedContext === null ? {} : { submittedContext }),
      });
      submittedDocumentRef.current = submittedDocumentSource(submittedContext) ?? null;
      workingDocumentSourcesRef.current = submittedContext === null ? null : structuredClone({
        documentContext: submittedContext.documentContext, references: submittedContext.references,
      });
      setReferenceIssue(null);
    } catch (error) {
      if (ownsOperation(owner, workspaceOperation.current)) {
        setWorkspaceIssue(error instanceof Error && !(error instanceof BackendClientError)
          ? { code: "SUBMISSION_INVALID", message: error.message, retryable: false, source: "protocol" }
          : workspaceError(error));
        focusComposer(owner);
      }
      return;
    } finally { finishWorkspaceOperation(owner); }
    turnOwnerRef.current = owner;
    frameOwnerRef.current = null;
    const specVersion = submittedContext?.writingSpec?.version ?? writingStore.getState().view?.version ?? null;
    setPendingUserText(draft);
    setWorkspaceIssue(null);
    setWritingProposal((current) => current === null ? null : { ...current, open: false });
    setWritingSuggestion(null);
    applyConversation({ type: "turn-started", generation, projectEpoch: owner.projectEpoch, text: draft, submittedContext, requestId: tracked.requestId, turnId, projectId: selected.projectId, sessionId: selected.sessionId });
    const settlement = tracked.result.then(async (result) => {
      if (!isCurrent()) return;
      workingDocumentSourcesRef.current = null;
      const next = applyConversation({ type: "turn-succeeded", generation, projectEpoch: owner.projectEpoch, requestId: tracked.requestId, projectId: selected.projectId, result });
      const answer = next.latestAnswer;
      if (answer === null || answer.requestId !== tracked.requestId) {
        const active = next.activeTurn;
        if (active === null || active.requestId !== tracked.requestId) return;
        const mismatch = protocolMismatch("The backend returned a mismatched conversation result.").uiError;
        const failed = applyConversation({ type: "turn-failed", generation, projectEpoch: owner.projectEpoch, requestId: tracked.requestId, projectId: selected.projectId, sessionId: selected.sessionId, message: mismatch.message, retryable: mismatch.retryable });
        if (failed.failure?.requestId === tracked.requestId) {
          setPendingUserText(null);
          setWorkspaceIssue(mismatch);
          focusComposer(owner);
        }
        return;
      }
      setLiveTurns((turns) => upsertLiveTurn(turns, {
        sessionId: answer.sessionId,
        turnId: answer.turnId,
        turnNumber: answer.turnNumber,
        userText: draft,
        submittedContext,
        assistantText: answer.text,
        responseKind: answer.responseKind,
      }));
      setPendingUserText(null);
      setWritingProposal((current) => proposalFromTurn(submittedContext, result, specVersion, current) ?? current);
      setWritingSuggestion(suggestionFromTurn(result, documentRef.current?.path ?? null, suggestedRef.current));
      commitApproval(clearApproval(approvalRef.current));
      if (result.extensionAction === "preview") {
        startExtensions(result.turnId);
      }
      if (state.session !== null) {
        dispatch({
          type: "session-created",
          session: {
            ...state.session,
            turnCount: Math.max(state.session.turnCount, answer.turnNumber),
          },
        });
      }
      setHistoryIssue(null);
      await stopPromiseRef.current;
      if (!isCurrent() || conversationRef.current.stopRequest !== null) return;
      await loadHistory(generation);
      if (!isCurrent()) return;
      scheduleOwnedFrame(owner, () => transcriptEndRef.current?.scrollIntoView({ block: "end" }));
      focusComposer(owner);
    }).catch(async (error: unknown) => {
      if (!isCurrent()) return;
      workingDocumentSourcesRef.current = null;
      const safe = workspaceError(error);
      const next = applyConversation({
        type: "turn-failed",
        cancelled: safe.code === "TURN_CANCELLED",
        generation,
        projectEpoch: owner.projectEpoch,
        requestId: tracked.requestId,
        projectId: selected.projectId,
        sessionId: selected.sessionId,
        message: safe.message,
        retryable: safe.retryable,
        turnLifecycle: safe.turnLifecycle ?? null,
      });
      if (next.failure?.requestId !== tracked.requestId) return;
      commitApproval(clearApproval(approvalRef.current));
      setWorkspaceIssue(safe);
      focusComposer(owner);
      await stopPromiseRef.current;
      if (!isCurrent() || conversationRef.current.stopRequest !== null) return;
      setPendingUserText(null);
      if (!isPersistedTurnFailure(next.failure) && next.submittedTurn?.accepted !== true && safe.source !== "transport") return;
      const operation = beginWorkspaceOperation("Refreshing saved conversation");
      if (operation === null) return;
      // beginWorkspaceOperation clears the banner for user gestures; this refresh is not one.
      setWorkspaceIssue(safe);
      const selectionIsCurrent = () => (
        ownsOperation(operation, workspaceOperation.current) && sameSelection(conversationRef.current.selected, selected)
      );
      await (async () => {
        try {
          await loadHistory(generation);
          const currentSession = state.session;
          if (
            !selectionIsCurrent() ||
            currentSession === null ||
            currentSession.sessionId !== selected.sessionId
          ) return;
          // A new durable failure adds one turn; a same-ID retry updates the last one.
          const data = await fetchTranscriptPage(
            selected.projectId,
            selected.sessionId,
            transcriptTailOffset(currentSession.turnCount + 1),
            TRANSCRIPT_PAGE_SIZE,
            api.sessionTranscript,
          );
          if (!selectionIsCurrent()) return;
          const savedTurn = data.items.find((turn) => turn.turnId === turnId);
          if (savedTurn !== undefined) {
            applyConversation({ type: "turn-acceptance-reconciled", generation, projectEpoch: operation.projectEpoch,
              projectId: selected.projectId, sessionId: selected.sessionId, turnId, state: savedTurn.state });
          }
          dispatch({
            type: "session-created",
            session: { ...currentSession, turnCount: data.total },
          });
          setTranscript(transcriptViewFrom(selected.projectId, selected.sessionId, data));
          setLiveTurns([]);
          setHistoryIssue(null);
          scheduleOwnedFrame(operation, () => transcriptEndRef.current?.scrollIntoView({ block: "end" }));
        } catch (reconciliationError: unknown) {
          if (!selectionIsCurrent()) return;
          const issue = workspaceError(reconciliationError);
          setWorkspaceIssue(safe);
          setHistoryIssue(`${next.submittedTurn?.accepted || isPersistedTurnFailure(next.failure) ? "The prompt is saved, but" : "Delivery is unconfirmed and"} the conversation state could not be refreshed. ${issue.message}`);
        } finally {
          finishWorkspaceOperation(operation);
        }
      })();
    }).finally(() => {
      if (turnSettlementPromiseRef.current === settlement) turnSettlementPromiseRef.current = null;
    });
    turnSettlementPromiseRef.current = settlement;
  }, [captureOwner, ownsOperation, scheduleOwnedFrame, applyConversation, beginWorkspaceOperation, finishWorkspaceOperation, focusComposer, loadHistory, state.session]);

  const sendNewTurn = useCallback(() => {
    applyConversation({ type: "new-turn-requested", generation: generationRef.current, projectEpoch: projectEpochRef.current });
    void sendTurn();
  }, [applyConversation, sendTurn]);

  /** Start a writing turn; only these buttons do, never the words of a message. */
  const startWritingAction = useCallback((kind: WritingActionKind) => {
    const { selected } = conversationRef.current;
    if (selected === null || (replacesWork(writingProposal, kind, selected.sessionId, proposalTarget().path) &&
        !window.confirm("This replaces the current proposal, including text that is not saved anywhere else. Continue?"))) return;
    applyConversation({ type: "new-turn-requested", generation: generationRef.current, projectEpoch: projectEpochRef.current });
    void sendTurn(kind === "try" ? trialAction(writingProposal, selected.sessionId, proposalTarget())
      : kind === "draft" ? draftAction(writingProposal, selected.sessionId) : { kind });
  }, [applyConversation, proposalTarget, sendTurn, writingProposal]);

  const previewExtensions = useCallback(() => {
    const flow = extensionFlow;
    if (!canPreviewExtensions(flow)) return;
    const operation = beginWorkspaceOperation("Previewing extensions");
    if (operation === null) return;
    const isCurrent = () => ownsOperation(operation, workspaceOperation.current);
    updateExtensionsFor(flow.triggerTurnId, beginExtensionPreview);
    void api.extensionsPreview().then((preview) => {
      if (!isCurrent()) return;
      updateExtensionsFor(flow.triggerTurnId, (current) => receiveExtensionPreview(current, preview));
    }).catch((error: unknown) => {
      if (!isCurrent()) return;
      const safe = workspaceError(error);
      updateExtensionsFor(flow.triggerTurnId, (current) => failExtensionFlow(current, safe.message));
    }).finally(() => finishWorkspaceOperation(operation));
  }, [ownsOperation, beginWorkspaceOperation, extensionFlow, finishWorkspaceOperation, updateExtensionsFor]);

  const decideBinding = useCallback((
    bindingHash: string,
    decision: Exclude<ExtensionBindingDecision, null>,
  ) => {
    updateExtensions((current) => current === null ? null : decideExtensionBinding(current, bindingHash, decision));
  }, [updateExtensions]);

  const applyExtensions = useCallback(() => {
    const flow = extensionFlow;
    if (flow === null) return;
    const plan = planExtensionApply(flow, state.session?.permissionMode, newLogicalTurnId);
    if (plan === null) return;
    const { submitting, request } = plan;
    const operation = beginWorkspaceOperation("Applying extensions");
    if (operation === null) return;
    const isCurrent = () => ownsOperation(operation, workspaceOperation.current);
    updateExtensionsFor(flow.triggerTurnId, () => submitting);
    void api.extensionsApply(request).then((report) => {
      if (!isCurrent()) return;
      if (report.sessionId !== state.session?.sessionId) {
        throw protocolMismatch("The backend returned an apply result for a different conversation turn.");
      }
      const alreadyVisible =
        (transcript?.sessionId === report.sessionId &&
          transcript.items.some((turn) => turn.turnId === report.turnId)) ||
        liveTurns.some((turn) =>
          turn.sessionId === report.sessionId && turn.turnId === report.turnId
        );
      updateExtensions((current) => settleExtensionApply(
        current,
        flow.triggerTurnId,
        request.turnId,
        report,
        state.session?.extensionRevision ?? -1,
      ));
      if (!alreadyVisible) {
        setLiveTurns((turns) => upsertLiveTurn(turns, {
          sessionId: report.sessionId,
          turnId: report.turnId,
          turnNumber: report.turnNumber,
          userText: report.displayInput,
          assistantText: report.text,
          responseKind: "command",
        }));
      }
      if (state.session !== null && !alreadyVisible) {
        dispatch({
          type: "session-created",
          session: {
            ...state.session,
            turnCount: Math.max(state.session.turnCount, report.turnNumber),
          },
        });
      }
      scheduleOwnedFrame(operation, () => transcriptEndRef.current?.scrollIntoView({ block: "end" }));
    }).catch((error: unknown) => {
      if (!isCurrent()) return;
      const safe = workspaceError(error);
      updateExtensionsFor(flow.triggerTurnId, (current) =>
        failExtensionApply(current, safe.message, safe.turnLifecycle));
    }).finally(() => finishWorkspaceOperation(operation));
  }, [ownsOperation, scheduleOwnedFrame, beginWorkspaceOperation, extensionFlow, finishWorkspaceOperation, liveTurns, state.session, transcript, updateExtensions, updateExtensionsFor]);

  const restartForExtensions = useCallback(() => {
    if (!canRestartForExtensions(extensionFlow)) return;
    runLifecycle("restart");
  }, [extensionFlow, runLifecycle]);

  // Re-read the saved list and transcript after a refresh failed; nothing is resent.
  const refreshSavedConversation = useCallback(() => {
    const selected = conversation.selected;
    if (selected === null || conversation.activeTurn !== null) return;
    const operation = beginWorkspaceOperation("Refreshing saved conversation");
    if (operation === null) return;
    const isCurrent = () => ownsOperation(operation, workspaceOperation.current) && sameSelection(conversationRef.current.selected, selected);
    void (async () => {
      try {
        await loadHistory(operation.generation);
        const currentSession = state.session;
        if (!isCurrent() || currentSession === null || currentSession.sessionId !== selected.sessionId) return;
        const data = await fetchTranscriptPage(selected.projectId, selected.sessionId,
          transcriptTailOffset(currentSession.turnCount + 1), TRANSCRIPT_PAGE_SIZE, api.sessionTranscript);
        if (!isCurrent()) return;
        dispatch({ type: "session-created", session: { ...currentSession, turnCount: data.total } });
        setTranscript(transcriptViewFrom(selected.projectId, selected.sessionId, data));
        setLiveTurns([]);
        setHistoryIssue(null);
      } catch (error: unknown) {
        if (isCurrent()) setHistoryIssue(`The conversation state could not be refreshed. ${workspaceError(error).message}`);
      } finally {
        if (isCurrent()) focusComposer(operation);
        finishWorkspaceOperation(operation);
      }
    })();
  }, [ownsOperation, beginWorkspaceOperation, conversation.activeTurn, conversation.selected, finishWorkspaceOperation, focusComposer, loadHistory, state.session]);

  const updateThinkingMode = useCallback(async (
    mode: "normal" | "extended",
  ) => {
    const selected = conversationRef.current.selected;
    if (selected === null || conversationRef.current.activeTurn !== null) return;
    const operation = beginWorkspaceOperation("Updating session controls");
    if (operation === null) return;
    const isCurrent = () => ownsOperation(operation, workspaceOperation.current);
    try {
      const data = await api.sessionSetThinking({ mode });
      if (!isCurrent()) return;
      if (data.sessionId !== selected.sessionId) {
        throw protocolMismatch("The backend returned controls for a different conversation.");
      }
      dispatch({
        type: "session-created",
        session: state.session === null
          ? data
          : { ...state.session, ...data },
      });
      focusComposer(operation);
    } catch (error) {
      if (isCurrent()) {
        setWorkspaceIssue(workspaceError(error));
        focusComposer(operation);
      }
    }
    finally { finishWorkspaceOperation(operation); }
  }, [ownsOperation, beginWorkspaceOperation, finishWorkspaceOperation, focusComposer, state.session]);

  const updatePermissionMode = useCallback(async (
    mode: PermissionMode,
  ) => {
    const selected = conversationRef.current.selected;
    if (selected === null || conversationRef.current.activeTurn !== null) return;
    const operation = beginWorkspaceOperation("Updating session controls");
    if (operation === null) return;
    const generation = operation.generation;
    const isCurrent = () => ownsOperation(operation, workspaceOperation.current);
    try {
      const data = await api.sessionSetPermission({ permissionMode: mode });
      if (!isCurrent()) return;
      const updatedMode = reconcilePermissionAck(
        generation,
        generationRef.current,
        selected.sessionId,
        data,
      );
      if (updatedMode === null) {
        if (!isCurrent()) return;
        throw protocolMismatch("The backend returned controls for a different conversation.");
      }
      dispatch({
        type: "session-created",
        session: state.session === null
          ? {
              sessionId: selected.sessionId,
              turnCount: 0,
              graphRecursionLimit: 64,
              thinkingMode: "normal",
              permissionMode: updatedMode,
              slashCommands: [],
              loadedSkills: [],
              mcpFamilies: [],
              startupDiagnostics: [],
              extensionRevision: 0,
            }
          : { ...state.session, permissionMode: updatedMode },
      });
      focusComposer(operation);
    } catch (error) {
      if (isCurrent()) {
        setWorkspaceIssue(workspaceError(error));
        focusComposer(operation);
      }
    } finally {
      finishWorkspaceOperation(operation);
    }
  }, [ownsOperation, beginWorkspaceOperation, finishWorkspaceOperation, focusComposer, state.session]);

  useEffect(() => { if (workspaceIssue !== null) focusComposer(); }, [focusComposer, workspaceIssue]);
  useEffect(() => {
    if (pendingUserText !== null) transcriptEndRef.current?.scrollIntoView({ block: "end" });
  }, [liveTurns.length, pendingUserText]);

  // A selected session with a saved prompt is already in the list (or will be after the next refresh).
  const selectedSaved = (state.session?.turnCount ?? 0) > 0;
  const interaction = conversationInteractionState(conversation);
  const idle = state.activeAction === null && !interaction.turnActive && workspaceBusy === null && !documentBusy && pendingApproval === null;
  const annotationControls = useMemo<AnnotationControls>(() => ({
    annotations: conversation.annotations, references: conversation.draftReferences, disabled: !idle || chooserOpen,
    onChange: (referenceId, comment) => applyConversation({ type: "annotation-changed", referenceId, comment,
      generation: conversation.backendGeneration, projectEpoch: conversation.projectEpoch }),
    onToggle: (referenceId, expanded) => applyConversation({ type: "annotation-toggled", referenceId, expanded,
      generation: conversation.backendGeneration, projectEpoch: conversation.projectEpoch }),
    onRemove: (referenceId) => applyConversation({ type: "reference-removed", referenceId,
      generation: conversation.backendGeneration, projectEpoch: conversation.projectEpoch }),
  }), [applyConversation, conversation.annotations, conversation.draftReferences, conversation.backendGeneration, conversation.projectEpoch, idle, chooserOpen]);
  const selectionCanJoinWriting = canAddToWriting(writing, documentValue?.path ?? null);
  const canStart = idle && (state.snapshot === null || state.snapshot.lifecycle === "stopped");
  const stopScreen = stopScreenState(
    conversation,
    state.activeAction === null && workspaceBusy === null && !documentBusy && pendingApproval === null,
    pendingUserText,
  );
  const { stopRecovery, stopping } = stopScreen;
  const canRestart = (idle || stopRecovery) && (state.phase === "crashed" || state.phase === "degraded" || state.snapshot?.childRunning === true);
  const canShutdown = idle && state.snapshot?.childRunning === true;
  const canCreateSession = idle && workspaceBusy === null && state.snapshot?.lifecycle === "ready" && state.diagnostics !== null && activeProjectId !== null;
  const canManageConversations = idle && !chooserOpen && state.snapshot?.lifecycle === "ready" &&
    state.diagnostics !== null && bindingGenerationRef.current === generationRef.current;
  const menuTargetsRunningConversation = conversationMenu !== null && sameSelection(
    conversation.stopRequest ?? conversation.activeTurn, { projectId: conversationMenu.projectId, sessionId: conversationMenu.session.sessionId },
  );
  const canDeleteConversation = !chooserOpen && state.snapshot?.lifecycle === "ready" &&
    state.diagnostics !== null && bindingGenerationRef.current === generationRef.current &&
    state.activeAction === null && workspaceBusy === null && (idle || menuTargetsRunningConversation);
  const renameTitleTooLong = renameDialog !== null && new TextEncoder().encode(renameDialog.title.trim()).length > 256;
  const shutdownMessage = shutdownSummary(state.snapshot);
  const selectedSummary = useMemo(() => {
    const selected = conversation.selected;
    if (selected === null) return null;
    if (sessionList?.projectId !== selected.projectId) return null;
    return sessionList.items.find((item) => item.sessionId === selected.sessionId) ?? null;
  }, [conversation.selected, sessionList]);
  // The sidebar shows only the opened project's list; a list left over from another project is never drawn.
  const openedList = project !== null && sessionList?.projectId === project.projectId ? sessionList : null;
  const visibleTranscript = selectionPreview?.transcript ?? transcript;
  const visibleTurns = useMemo(() => mergeConversationTurns(
    visibleTranscript === null
      ? []
      : visibleTranscript.items.map((turn) => ({ sessionId: visibleTranscript.sessionId, turn })),
    selectionPreview === null ? liveTurns : [],
    selectionPreview !== null || pendingUserText === null || conversation.activeTurn === null
      ? null
      : {
          sessionId: conversation.activeTurn.sessionId,
          turnId: conversation.activeTurn.turnId,
          userText: pendingUserText,
          submittedContext: conversation.submittedContext,
          activity: conversation.activeTurn.activity,
        },
  ), [conversation.activeTurn, liveTurns, pendingUserText, selectionPreview, visibleTranscript]);
  const renderConversation = activeProjectId !== null && state.phase === "session-ready" && state.session !== null && conversation.selected?.projectId === activeProjectId;
  const retryControlsMatch = retrySettingsMatch(conversation.submittedContext, state.session?.permissionMode ?? "ask", state.session?.thinkingMode ?? "normal");
  const documentDirty = documentValue !== null && documentValue.sourceText !== documentBaselineRef.current?.sourceText;
  const activeSession = renderConversation ? state.session : null;

  const retryDraftReady = hasDraftRequest(conversation);
  const savedTurnFailed = conversation.failure !== null && !conversation.failure.cancelled && conversation.submittedContext !== null;
  const hasDraft = conversation.draft.length > 0 || conversation.draftReferences.length > 0 || writing.draft !== null;
  const unsaved = unsavedWork({
    documentPath: documentValue?.path ?? null, documentDirty, requirementsDraft: writing.draft !== null,
    message: conversation.draft || (resumeDraftRef.current ?? ""), references: conversation.draftReferences.length, proposal: writingProposal,
  });
  const unsavedRef = useRef(unsaved);
  unsavedRef.current = unsaved;
  const hasUnsaved = unsaved.length > 0;
  useEffect(() => {
    if (!hasUnsaved) return;
    const listener = listenCloseRequested(() => unsavedRef.current.length === 0 || window.confirm(closeQuestion(unsavedRef.current)));
    listener.catch((error: unknown) => setWorkspaceIssue(workspaceError(error)));
    return () => { void listener.then((remove) => remove(), () => undefined); };
  }, [hasUnsaved]);
  const chooserVisible = chooserOpen && state.snapshot?.lifecycle === "ready" && state.diagnostics !== null;
  const lifecycleBlocked = interaction.turnActive || documentBusy || pendingApproval !== null || workspaceBusy !== null;
  const lifecycleReady = state.snapshot?.lifecycle === "ready";
  const writingActionsReady = renderConversation && conversation.selected !== null && lifecycleReady && idle && !writing.saving;

  const [sidebarViewState, setSidebarViewState] = useState<SidebarViewState>(INITIAL_SIDEBAR_VIEW_STATE);
  const {
    outline: documentOutline,
    collapsedIds: outlineCollapsedIds,
    toggleCollapsed: toggleOutlineCollapsed,
    setCollapsed: setOutlineCollapsed,
    refreshNow: refreshOutlineNow,
  } = useDocumentOutline(documentValue);
  const outlineTrackerRef = useRef<OutlineTracker | null>(null);
  if (outlineTrackerRef.current === null) {
    outlineTrackerRef.current = createOutlineTracker();
  }
  const editorOutlineHandleRef = useRef<EditorOutlineHandle | null>(null);
  const outlineFileKey = documentValue ? `${documentValue.rootPath}\0${documentValue.path}` : null;
  const lastTrackedFileKeyRef = useRef<string | null>(outlineFileKey);

  useEffect(() => {
    if (lastTrackedFileKeyRef.current !== outlineFileKey) {
      lastTrackedFileKeyRef.current = outlineFileKey;
      outlineTrackerRef.current?.reset();
    }
    outlineTrackerRef.current?.setOutline(documentOutline);
  }, [outlineFileKey, documentOutline]);

  const handleOutlineCursorLine = useCallback((lineNumber: number) => {
    outlineTrackerRef.current?.reportCursorLine(lineNumber);
  }, []);
  const handleOutlineViewport = useCallback(({ topLine, scrollTop }: { topLine: number; scrollTop: number }) => {
    outlineTrackerRef.current?.reportViewport(topLine, scrollTop);
  }, []);
  const handleEditorOutlineHandle = useCallback((handle: EditorOutlineHandle | null) => {
    editorOutlineHandleRef.current = handle;
  }, []);
  const handleSelectOutlineNode = useCallback((node: OutlineNode) => {
    const currentDoc = documentRef.current;
    performOutlineClick({
      clickedNode: node,
      outline: documentOutline,
      currentSourceText: currentDoc?.sourceText ?? null,
      refreshOutline: () => (
        currentDoc ? refreshOutlineNow(currentDoc.path, currentDoc.sourceText) : emptyOutlineDocument()
      ),
      tracker: outlineTrackerRef.current!,
      handle: editorOutlineHandleRef.current,
    });
  }, [documentOutline, refreshOutlineNow]);
  const handleSelectSidebarView = useCallback((target: SidebarView) => {
    setSidebarViewState((prev) => selectSidebarView(prev, target));
  }, []);

  const [sidebarWidthPx, setSidebarWidthPx] = useState<number | null>(() => readSidebarWidth());
  const [documentRatio, setDocumentRatio] = useState<number | null>(() => readDocumentRatio());
  const shellRef = useRef<HTMLDivElement>(null);
  const workspaceRef = useRef<HTMLDivElement>(null);

  const shellStyle = useMemo<CSSProperties>(() => {
    if (sidebarWidthPx === null) return {};
    return {
      "--sidebar-width": `${sidebarWidthPx}px`,
      "--sidebar-track": "clamp(160px, min(var(--sidebar-width), var(--sidebar-viewport-max)), 420px)",
    } as CSSProperties;
  }, [sidebarWidthPx]);

  const workspaceStyle = useMemo<CSSProperties>(() => {
    if (documentRatio === null) return {};
    const { documentFr, conversationFr } = documentSplitFrValues(documentRatio);
    return {
      "--document-fr": documentFr,
      "--conversation-fr": conversationFr,
    } as CSSProperties;
  }, [documentRatio]);

  const readActivityBarWidth = useCallback((): number => {
    const shellEl = shellRef.current;
    if (!shellEl || typeof getComputedStyle !== "function") return ACTIVITY_BAR_WIDTH;
    const raw = parseFloat(getComputedStyle(shellEl).getPropertyValue("--activity-bar-width"));
    return Number.isFinite(raw) ? raw : ACTIVITY_BAR_WIDTH;
  }, []);

  const applySidebarWidthCss = useCallback((widthPx: number) => {
    const el = shellRef.current;
    if (!el) return;
    el.style.setProperty("--sidebar-width", `${widthPx}px`);
    el.style.setProperty("--sidebar-track", "clamp(160px, min(var(--sidebar-width), var(--sidebar-viewport-max)), 420px)");
  }, []);

  const applyDocumentRatioCss = useCallback((ratio: number) => {
    const el = workspaceRef.current;
    if (!el) return;
    const { documentFr, conversationFr } = documentSplitFrValues(ratio);
    el.style.setProperty("--document-fr", documentFr);
    el.style.setProperty("--conversation-fr", conversationFr);
  }, []);

  const startSidebarDrag = useCallback(() => {
    const shellEl = shellRef.current;
    if (!shellEl) return null;
    const sidebarEl = shellEl.querySelector<HTMLElement>(":scope > .sidebar");
    return {
      startPx: sidebarEl ? sidebarEl.getBoundingClientRect().width : (sidebarWidthPx ?? DEFAULT_SIDEBAR_WIDTH),
      containerPx: shellEl.getBoundingClientRect().width,
    };
  }, [sidebarWidthPx]);

  const moveSidebarDrag = useCallback((start: { startPx: number; containerPx: number }, deltaX: number) => {
    const next = computeDraggedSidebarWidth(start.startPx, deltaX, start.containerPx, {
      activityBarWidth: readActivityBarWidth(),
      resizerWidth: RESIZER_WIDTH,
    });
    applySidebarWidthCss(next);
  }, [applySidebarWidthCss, readActivityBarWidth]);

  const endSidebarDrag = useCallback((start: { startPx: number; containerPx: number }, deltaX: number) => {
    const next = computeDraggedSidebarWidth(start.startPx, deltaX, start.containerPx, {
      activityBarWidth: readActivityBarWidth(),
      resizerWidth: RESIZER_WIDTH,
    });
    applySidebarWidthCss(next);
    writeSidebarWidth(next);
    setSidebarWidthPx(next);
  }, [applySidebarWidthCss, readActivityBarWidth]);

  const stepSidebarWidth = useCallback((action: ResizerKeyboardAction) => {
    const shellEl = shellRef.current;
    const containerPx = shellEl ? shellEl.getBoundingClientRect().width : undefined;
    const sidebarEl = shellEl?.querySelector<HTMLElement>(":scope > .sidebar");
    const current = sidebarWidthPx ?? (sidebarEl ? sidebarEl.getBoundingClientRect().width : DEFAULT_SIDEBAR_WIDTH);
    const next = computeKeyboardSidebarWidth(current, action, containerPx, {
      activityBarWidth: readActivityBarWidth(),
      resizerWidth: RESIZER_WIDTH,
    });
    applySidebarWidthCss(next);
    writeSidebarWidth(next);
    setSidebarWidthPx(next);
  }, [applySidebarWidthCss, readActivityBarWidth, sidebarWidthPx]);

  const resetSidebarWidth = useCallback(() => {
    clearSidebarWidth();
    const el = shellRef.current;
    if (el) {
      el.style.removeProperty("--sidebar-width");
      el.style.removeProperty("--sidebar-track");
    }
    setSidebarWidthPx(null);
  }, []);

  const startWorkspaceDrag = useCallback(() => {
    const wsEl = workspaceRef.current;
    if (!wsEl) return null;
    const docEl = wsEl.querySelector<HTMLElement>(":scope > .document-pane");
    const containerPx = wsEl.getBoundingClientRect().width;
    const startPx = docEl ? docEl.getBoundingClientRect().width : (containerPx - RESIZER_WIDTH) * (documentRatio ?? DEFAULT_DOCUMENT_RATIO);
    return { startPx, containerPx };
  }, [documentRatio]);

  const moveWorkspaceDrag = useCallback((start: { startPx: number; containerPx: number }, deltaX: number) => {
    const next = computeDraggedDocumentRatio(start.startPx, deltaX, start.containerPx, RESIZER_WIDTH);
    applyDocumentRatioCss(next);
  }, [applyDocumentRatioCss]);

  const endWorkspaceDrag = useCallback((start: { startPx: number; containerPx: number }, deltaX: number) => {
    const next = computeDraggedDocumentRatio(start.startPx, deltaX, start.containerPx, RESIZER_WIDTH);
    applyDocumentRatioCss(next);
    writeDocumentRatio(next);
    setDocumentRatio(next);
  }, [applyDocumentRatioCss]);

  const stepWorkspaceRatio = useCallback((action: ResizerKeyboardAction) => {
    const wsEl = workspaceRef.current;
    const containerPx = wsEl ? wsEl.getBoundingClientRect().width : 0;
    const docEl = wsEl?.querySelector<HTMLElement>(":scope > .document-pane");
    const paneArea = containerPx > RESIZER_WIDTH ? containerPx - RESIZER_WIDTH : 1000;
    const currentDocPx = docEl ? docEl.getBoundingClientRect().width : paneArea * (documentRatio ?? DEFAULT_DOCUMENT_RATIO);
    const next = computeKeyboardDocumentRatio(currentDocPx, action, containerPx, RESIZER_WIDTH);
    applyDocumentRatioCss(next);
    writeDocumentRatio(next);
    setDocumentRatio(next);
  }, [applyDocumentRatioCss, documentRatio]);

  const resetWorkspaceRatio = useCallback(() => {
    clearDocumentRatio();
    const el = workspaceRef.current;
    if (el) {
      el.style.removeProperty("--document-fr");
      el.style.removeProperty("--conversation-fr");
    }
    setDocumentRatio(null);
  }, []);

  const outlineViewNode = (
    <OutlineView
      documentPath={documentValue?.path ?? null}
      outline={documentOutline}
      collapsedIds={outlineCollapsedIds}
      tracker={outlineTrackerRef.current}
      onToggleCollapse={toggleOutlineCollapsed}
      onSetCollapsed={setOutlineCollapsed}
      onSelect={handleSelectOutlineNode}
    />
  );

  return (
    <div className={`app-shell${sidebarViewState.collapsed ? " sidebar-collapsed" : ""}`} ref={shellRef} style={shellStyle}>
      <a className="skip-link" href="#main-workspace">Skip to main workspace</a>
      <ActivityBar
        view={sidebarViewState.view}
        collapsed={sidebarViewState.collapsed}
        inert={deleteDialog !== null}
        research={researchUpdating ? "updating" : researchIssue !== null ? "failed" : null}
        onSelectView={handleSelectSidebarView}
      />
      {!sidebarViewState.collapsed && (
        <>
          <Sidebar
            inert={deleteDialog !== null} phase={state.phase} snapshot={state.snapshot} hasError={state.error !== null}
            project={project} list={openedList} selected={conversation.selected} selectedSaved={selectedSaved} historyLoaded={historyGeneration !== null}
            newConversationDisabled={!canCreateSession || interaction.turnActive}
            chooserDisabled={!idle || !lifecycleReady || state.diagnostics === null}
            selectionDisabled={lifecycleBlocked}
            canStart={canStart} canRestart={canRestart} canShutdown={canShutdown}
            onCreateConversation={createSession} onShowChooser={showProjectChooser}
            onSelectConversation={(projectId, session) => void selectConversation(projectId, session)}
            onLoadMore={loadMoreSessions}
            onOpenMenu={(menu, returnFocus) => { conversationMenuReturnFocusRef.current = returnFocus; setConversationMenu(menu); }}
            onLifecycle={runLifecycle}
            view={sidebarViewState.view}
            outlineContent={outlineViewNode}
            researchContent={<ResearchStatusView
              projectId={activeProjectId} report={researchReport} issue={researchIssue}
              updating={researchUpdating} progress={researchProgress}
              disabled={!lifecycleReady} onRefresh={() => void loadResearchStatus("refresh")}
              onCancel={cancelResearchUpdate}
            />}
          />
          <ColumnResizer
            className="column-resizer-sidebar"
            label="Resize sidebar width"
            valueNow={sidebarWidthPx ?? DEFAULT_SIDEBAR_WIDTH}
            valueMin={MIN_SIDEBAR_WIDTH}
            valueMax={MAX_SIDEBAR_WIDTH}
            inert={deleteDialog !== null}
            onDragStart={startSidebarDrag}
            onDragMove={moveSidebarDrag}
            onDragEnd={endSidebarDrag}
            onKeyboardStep={stepSidebarWidth}
            onReset={resetSidebarWidth}
          />
        </>
      )}

      <main id="main-workspace" className="main-workspace" tabIndex={-1} inert={deleteDialog !== null}>
        <header className="workspace-header"><div><p className="eyebrow">CURRENT CONVERSATION</p><h2>{selectionPreview?.title ?? selectedSummary?.title ?? (conversation.selected === null ? "Start a local research conversation" : "New conversation")}</h2></div><span className="header-status" role="status" aria-live="polite">{workspaceBusy ?? phaseLabels[state.phase]}</span></header>
        <div className="writing-workspace" ref={workspaceRef} style={workspaceStyle}>
          <DocumentPane
            document={documentValue} dirty={documentDirty} busy={documentBusy} notice={documentNotice}
            header={{
              openDisabled: activeProjectId === null || workspaceBusy !== null || interaction.turnActive || documentBusy || rootPath.trim() === "" || !lifecycleReady,
              saveDisabled: documentValue === null || documentBusy || !lifecycleReady,
              undoDisabled: lastDocumentAction === null || documentBusy || interaction.turnActive,
              onOpen: () => void openDocument(),
              onSave: () => void saveDocument(),
              onUndo: () => lastDocumentAction !== null && void applyDocumentOperation({ turnId: lastDocumentAction.turnId, undoOfCallId: lastDocumentAction.callId }),
            }}
            writing={documentValue === null ? null : {
              state: writing, store: writingStore, open: writingOpen, onOpenChange: setWritingOpen,
              disabled: !lifecycleReady || !idle,
              onAnalyze: writingActionsReady && !conversation.draft.trimStart().startsWith("/") ? () => startWritingAction("analyze") : null,
            }}
            editor={{
              loadId: documentLoadId, onChange: updateDocument, annotationControls, citationEntries,
              onAddReference: renderConversation && idle && !chooserOpen ? addDocumentReference : undefined,
              onCursorLine: handleOutlineCursorLine,
              onViewport: handleOutlineViewport,
              onHandle: handleEditorOutlineHandle,
            }}
            citation={lifecycleReady ? {
              refreshToken: citationRefresh, api, contextPayload: documentContextPayload, onEntries: setCitationEntries,
              requestAdd: requestCitationAdd, writesDisabled: interaction.turnActive || documentBusy || pendingApproval !== null,
            } : null}
            conflict={documentConflict} onResolveConflict={(resolution) => void resolveDocumentConflict(resolution)}
          />
          <ColumnResizer
            className="column-resizer-workspace"
            label="Resize document and conversation panels"
            valueNow={Math.round((documentRatio ?? DEFAULT_DOCUMENT_RATIO) * 100)}
            valueMin={Math.round(MIN_DOCUMENT_RATIO * 100)}
            valueMax={Math.round(MAX_DOCUMENT_RATIO * 100)}
            inert={deleteDialog !== null}
            onDragStart={startWorkspaceDrag}
            onDragMove={moveWorkspaceDrag}
            onDragEnd={endWorkspaceDrag}
            onKeyboardStep={stepWorkspaceRatio}
            onReset={resetWorkspaceRatio}
          />
        <div className={`workspace-body${(renderConversation || selectionPreview !== null) ? " conversation-workspace-body" : ""}`}>
          {extensionFlow !== null && <ExtensionPanel
            flow={extensionFlow}
            busy={workspaceBusy !== null || state.activeAction !== null || interaction.turnActive}
            canRestart={canRestart}
            permissionMode={state.session?.permissionMode ?? "ask"}
            onPreview={previewExtensions}
            onDecision={decideBinding}
            onApply={applyExtensions}
            onRestart={restartForExtensions}
          />}
          {selectionPreview === null && (state.error !== null || workspaceIssue !== null || conversation.failure !== null) && <RecoveryNotice
            kicker={conversation.failure === null ? (workspaceIssue ?? state.error)?.code : failureLifecycleLabel(conversation.failure)}
            title={state.phase === "crashed" ? "The local backend stopped unexpectedly" : conversation.failure?.cancelled ? "Turn stopped" : "Action required"}
            message={conversation.failure?.message ?? (workspaceIssue ?? state.error)?.message}
            actions={{
              retryTurn: conversation.failure?.retryable && (conversation.failure.draftPreserved || conversation.submittedTurn?.turnId === conversation.failure.turnId)
                ? { onClick: () => void sendTurn(), disabled: interaction.turnActive || workspaceBusy !== null || !retryControlsMatch } : undefined,
              retryRuntime: lifecycleReady && state.diagnostics === null ? { onClick: () => loadDiagnostics(true), disabled: !idle } : undefined,
              restart: state.phase === "crashed" || state.phase === "degraded" ? { onClick: () => runLifecycle("restart"), disabled: !canRestart } : undefined,
              start: canStart ? { onClick: () => runLifecycle("start") } : undefined,
            }}
          />}
          {stopScreen.showStopFailure && conversation.stopRequest !== null && <StopFailureNotice
            error={conversation.stopRequest.error}
            pendingMessage={stopScreen.showPendingMessage ? pendingUserText : null}
            restart={stopScreen.showRestartInPanel ? { disabled: !canRestart, onClick: () => runLifecycle("restart") } : null}
            onRetryStop={stopTurn}
          />}
          {selectionPreview === null && historyIssue !== null && <HistoryNotice issue={historyIssue}
            disabled={interaction.turnActive || workspaceBusy !== null} onRefresh={refreshSavedConversation} />}
          {(state.phase === "starting" || (state.snapshot === null && state.error === null)) && <PreparingState />}
          {state.phase === "stopped" && state.snapshot !== null && state.error === null && <StoppedState
            canStart={canStart} shutdownMessage={shutdownMessage} onStart={() => runLifecycle("start")} />}
          {(state.phase === "starting" || state.phase === "restarting" || state.phase === "shutting-down") && <TransitionState label={phaseLabels[state.phase]} />}
          {state.phase === "busy" && <LocalRequestState creatingSession={state.activeAction === "session"} />}
          {selectionPreview === null && activeProjectId !== null && state.phase === "backend-ready" && state.diagnostics !== null && <BackendReadyCard
            diagnostics={state.diagnostics} canCreate={canCreateSession} canShutdown={canShutdown}
            onCreate={createSession} onShutdown={() => runLifecycle("shutdown")} />}

          {selectionPreview !== null && <section className="conversation-surface" aria-label="Saved conversation preview" aria-busy="true">
            <p className="control-state" role="status">Preparing this conversation… You can read the saved messages while it loads.</p>
            <Transcript turns={visibleTurns} projectId={visibleTranscript?.projectId ?? activeProjectId ?? undefined} annotationControls={annotationControls}
              transcriptRef={transcriptRef} endRef={transcriptEndRef} />
          </section>}
          {selectionPreview === null && activeSession !== null && <section className="conversation-surface" aria-label="Conversation workspace">
            <Transcript turns={visibleTurns} projectId={visibleTranscript?.projectId ?? activeProjectId ?? undefined} annotationControls={annotationControls}
              transcriptRef={transcriptRef} endRef={transcriptEndRef} empty
              hasOlder={transcript?.hasOlder ?? false} issue={transcript?.issue ?? null}
              loadOlderDisabled={workspaceBusy !== null || interaction.turnActive} onLoadOlder={loadOlder}>
              {writingSuggestion !== null && canAddToWriting(writing, writingSuggestion.path) && <WritingSuggestionCard
                suggestion={writingSuggestion} writing={writing} disabled={!idle || !lifecycleReady} onAccept={() => void acceptSuggestion()} />}
              {writingProposal !== null && writingProposal.sessionId === conversation.selected?.sessionId && <WritingProposalCard
                proposal={writingProposal} disabled={!idle}
                unusable={proposalUnusable(writingProposal, {
                  path: documentValue?.path ?? null, sourceText: documentValue?.sourceText ?? null, specVersion: writing.view?.version ?? null,
                })}
                canAdd={canAddToWriting(writing, documentValue?.path ?? null)}
                onChange={setWritingProposal} onAdd={addProposalToWriting}
                onCreate={() => void createDocument()} onOpenCreated={() => void openCreatedDocument()} onDiscard={() => setWritingProposal(null)} />}
            </Transcript>
            <ComposerNotices
              savedTurn={savedTurnFailed ? conversation.submittedContext : null} controlsMatch={retryControlsMatch}
              canSendNew={retryDraftReady} sendNewDisabled={!idle} onSendNew={sendNewTurn} referenceIssue={referenceIssue} />
            <Composer
              key={`${state.snapshot?.generation}:${conversation.selected?.projectId}:${conversation.selected?.sessionId}`}
              draft={conversation.draft} textareaRef={composerRef}
              references={conversation.draftReferences}
              annotationControls={annotationControls}
              thinkingMode={activeSession.thinkingMode} permissionMode={activeSession.permissionMode}
              turnActive={interaction.turnActive} stopping={stopping} onStop={stopTurn}
              controlsDisabled={lifecycleBlocked}
              onThinkingChange={(mode) => void updateThinkingMode(mode)}
              onPermissionChange={(mode) => void updatePermissionMode(mode)}
              turnHint={conversation.activeTurn === null || conversation.submittedContext?.requestedThinkingMode !== "extended" ? undefined
                : conversation.submittedContext.writingAction !== undefined ? "Normal for this writing turn; Extended resumes afterward."
                  : conversation.submittedContext.documentContext !== undefined ? "Normal for this document turn; Extended resumes afterward." : undefined}
              writingDisabled={!writingActionsReady}
              onWritingAction={startWritingAction}
              onRemoveReference={(referenceId) => applyConversation({ type: "reference-removed", generation: conversation.backendGeneration, projectEpoch: conversation.projectEpoch, referenceId })}
              skills={state.session?.loadedSkills ?? []}
              onSkillPicked={(name) => selectedSkillNamesRef.current.add(name)}
              commands={composerSlashCommands(state.session, conversation.selected, state.snapshot?.generation, slashCatalogOwner,
                lifecycleReady && state.phase === "session-ready" && idle)}
              disabled={conversation.selected === null || interaction.turnActive || workspaceBusy !== null}
              sendDisabled={interaction.sendDisabled || documentBusy || writing.saving || pendingApproval !== null || workspaceBusy !== null || (conversation.failure !== null && !conversation.failure.cancelled && !retryControlsMatch)}
              onChange={(draft) => applyConversation({ type: "draft-changed", draft })}
              onSubmit={() => void sendTurn()}
            />
            <details className="session-meta"><summary>Session details · {activeSession.turnCount} turns</summary><p>Session {activeSession.sessionId}</p></details>
          </section>}
          {(state.phase === "degraded" || state.phase === "crashed") && state.diagnostics !== null && <RuntimeDetails diagnostics={state.diagnostics} />}
        </div>
        </div>
      </main>
      {conversationMenu !== null && <ConversationMenu
        left={conversationMenu.left} top={conversationMenu.top} menuRef={conversationMenuRef}
        canRename={canManageConversations && !conversationMenu.session.transient && conversationMenu.session.status === "ready"}
        canDelete={canDeleteConversation}
        onRename={() => {
          setRenameDialog({ projectId: conversationMenu.projectId, sessionId: conversationMenu.session.sessionId,
            title: conversationMenu.session.title, issue: null, owner: captureOwner("Rename dialog") });
          setConversationMenu(null);
        }}
        onDelete={() => {
          setDeleteDialog({ projectId: conversationMenu.projectId, sessionId: conversationMenu.session.sessionId,
            title: conversationMenu.session.title, status: null, issue: null, owner: captureOwner("Delete dialog") });
          setConversationMenu(null);
        }}
        onClose={() => { setConversationMenu(null); conversationMenuReturnFocusRef.current?.focus(); }}
        onDismiss={() => setConversationMenu(null)} />}
      {renameDialog !== null && <RenameConversationDialog
        title={renameDialog.title} issue={renameDialog.issue} titleTooLong={renameTitleTooLong}
        busy={workspaceBusy !== null} saving={workspaceBusy === "Renaming conversation"} canSave={canManageConversations}
        onTitleChange={(title) => setRenameDialog({ ...renameDialog, title, issue: null })}
        onSubmit={() => void renameConversation()}
        onCancel={() => { setRenameDialog(null); conversationMenuReturnFocusRef.current?.focus(); }} />}
      {deleteDialog !== null && <DeleteConversationDialog title={deleteDialog.title} status={deleteDialog.status} error={deleteDialog.issue}
        onConfirm={() => void deleteConversation()} onCancel={() => {
          setDeleteDialog(null);
          scheduleOwnedFrame(deleteDialog.owner, () => conversationMenuReturnFocusRef.current?.focus());
        }} />}
      {chooserVisible && <ProjectChooser
        switching={project !== null} candidate={candidate} candidateHistory={candidateHistory} issue={chooserIssue} busyLabel={workspaceBusy}
        documentDirty={documentDirty} dirtyChoice={dirtyChoice} hasDraft={hasDraft} discardDraft={discardDraft}
        onHistoryChange={setCandidateHistory} onDirtyChoiceChange={setDirtyChoice} onDiscardDraftChange={setDiscardDraft}
        onBrowse={() => void chooseProject("inspect", true)} onInspectHistory={() => void chooseProject("inspect")}
        onConfirm={(action) => void chooseProject(action)} onCancel={() => setChooserOpen(false)} />}
      {chatSelection !== null && renderConversation && idle && !chooserOpen && deleteDialog === null && <div className="chat-selection-actions"
        style={{ top: chatSelection.top, left: Math.max(8, Math.min(chatSelection.left, window.innerWidth - (selectionCanJoinWriting ? 330 : 180))) }}
        onPointerDown={(event) => event.preventDefault()}>
        <button type="button" className="chat-reference-action" onClick={() => void addChatReference()}>Comment on selection</button>
        {selectionCanJoinWriting && <button type="button" className="chat-reference-action" title={`Add to the writing requirements for ${documentValue?.path.split("/").at(-1)}`}
          onClick={addChatToWriting}>Add to Writing</button>}
      </div>}
      {pendingApproval !== null && deleteDialog === null && <ApprovalDialog
        approval={pendingApproval}
        resolving={approvalResolving || conversation.stopRequest !== null}
        onStop={(conversation.activeTurn?.turnId ?? conversation.stopRequest?.turnId) === pendingApproval.turnId ? stopTurn : undefined}
        stopping={stopping}
        stopError={conversation.stopRequest?.error ?? undefined}
        onResolve={resolvePendingApproval}
        returnFocus={returnApprovalFocus}
        allowDocumentEditing={documentValue !== null}
      />}
    </div>
  );
}
