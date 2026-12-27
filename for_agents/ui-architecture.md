# UI Architecture

<!-- for_agents: verified=0ee8ef9 date=2026-12-13 -->

> Rechecked shell, sidebar, layout and editor. Other material (carried from 32cf47f).

## Surfaces

| Surface | Component anchor | Shown when | Notes |
|---|---|---|---|
| Shell | `app/desktop/src/App.tsx` | Always | ActivityBar, optional Sidebar and separator, main workspace. Delete dialog makes background inert. |
| Sidebar | `app/desktop/src/components/Sidebar.tsx` | Expanded | Brand and lifecycle controls surround Conversations (project and session actions), Outline or Research Status |
| Outline | `app/desktop/src/components/OutlineView.tsx` | Outline view | Tree highlights current section or its visible collapsed ancestor |
| Research Status | `app/desktop/src/components/ResearchStatusView.tsx` | Research view | Project-filtered overview, skipped turns, expandable evidence, superseded markers and abandoned group |
| Source document pane | `app/desktop/src/components/DocumentPane.tsx::DocumentPane` | Always (left half of `.writing-workspace`) | `DocumentHeader` (`•••` menu, dirty dot, `Working...`, `Writing` toggle), conditional `WritingPanel`, `DocumentEditor`, conditional `CitationPanel` and `DocumentConflictPanel` |
| Monaco source editor | `app/desktop/src/DocumentEditor.tsx::DocumentEditor` | Inside `DocumentPane` | Shows `.document-editor-empty` until a file opens; dynamically imports local Monaco + worker; portals `AnnotationComment` widgets |
| Citations panel | `app/desktop/src/CitationPanel.tsx::CitationPanel` | `documentValue !== null` and `lifecycle === "ready"` | Starts collapsed per `document.path`; summary bar turns red and auto-expands on initial or `0 -> >0` problems or `Preview`; `ExportMenu` renders in flow |
| Document conflict chooser | `app/desktop/src/components/DocumentPane.tsx::DocumentPane` | `documentConflict !== null` | `DocumentConflictPanel` compares Original, Current editor, Current disk, and Candidate; blocks project switching |
| Lifecycle & empty cards | `app/desktop/src/components/StatusNotices.tsx` | Phase is `starting`, `stopped`, `restarting`, `shutting-down`, `busy`, or `backend-ready` | `PreparingState`, `StoppedState`, `TransitionState`, `LocalRequestState`, `BackendReadyCard` (embeds `RuntimeDetails`) |
| Error & recovery banners | `app/desktop/src/components/StatusNotices.tsx` | Backend/workspace/turn error, Stop failure, or failed refresh | `RecoveryNotice` (4 optional actions), `StopFailureNotice` (`Retry Stop`), `HistoryNotice` (`Refresh without resending`) |
| Extension review card | `app/desktop/src/components/ExtensionPanel.tsx::ExtensionPanel` | `extensionFlow !== null` (after `/extension-management`) | Phases: `ready` -> `previewing` -> `review` (per-binding `Approve`/`Deny` in Ask) -> `applying` -> `applied`/`restarting`/`loaded`/`error` |
| Conversation transcript | `app/desktop/src/components/Transcript.tsx::Transcript` | Active session (`renderConversation`) or `selectionPreview !== null` | `Load older turns`, `.conversation-empty`, `RestoredTurn` (lazy `<details>` tool cards), `CompletedTurn`, `PendingTurn` |
| Passage comment widgets | `app/desktop/src/components/Annotation.tsx::AnnotationComment` | Selection commented in Monaco or transcript | Numbered circular badge + expandable popup; floating `Add comment` (Monaco widget) and fixed `Comment on selection` (`App.tsx`) |
| Composer & menus | `app/desktop/src/components/Composer.tsx::Composer` | Active session (`activeSession !== null` and no preview) | `ComposerNotices`, `ReferenceCards`, comment batch pills, `SlashCommandList` (`/` or `@`), `<textarea>`, `ThinkingControl`, `PermissionControl`, `Send`/`Stop` |
| Project chooser modal | `app/desktop/src/components/ProjectChooser.tsx::ProjectChooser` | Cold start once ready (`chooserOpen` starts `true`), or `Open/Switch project` | `ModalDialog`: `Choose project folder...`, `History directory` + `Inspect`, dirty-document radios, draft-discard checkbox |
| Conversation menu & dialogs | `app/desktop/src/components/ConversationDialogs.tsx` | Right-click on sidebar row (`ConversationMenu`), `Rename`, or `Delete` | Fixed context menu; `RenameConversationDialog` (`<form>`); `DeleteConversationDialog` (stops running turn first) |
| Single-operation approval | `app/desktop/src/components/ApprovalDialog.tsx::ApprovalDialog` | `pendingApproval !== null && deleteDialog === null` | Modal for Bash without open file; non-modal top-right `.document-approval-backdrop` when `allowDocumentEditing` or `approval.operation` is set |

## Component tree

- `app/desktop/src/main.tsx` mounts `app/desktop/src/App.tsx`.
  - `app/desktop/src/components/ActivityBar.tsx`, optional Sidebar and `app/desktop/src/components/ColumnResizer.tsx`.
  - Main header and writing workspace
    - DocumentPane with DocumentEditor, CitationPanel and conflict controls. A second ColumnResizer separates it from the conversation.
    - Conversation body with status, extension and transcript views plus Composer. `app/desktop/src/components/messageParts.tsx` renders message cards with `app/desktop/src/SafeContent.tsx`. `app/desktop/src/components/ComposerControls.tsx` owns control presentation.
  - Conversation, project and approval dialogs.

## State ownership

| State | Owner | Source of truth | Persisted | Mutated by |
|---|---|---|---|---|
| View and collapse | App | `app/desktop/src/lib/sidebar.ts` | Memory | Start in Conversations. File open selects Outline, project clear selects Conversations. Both preserve collapse. |
| Outline and folds | `app/desktop/src/hooks/useDocumentOutline.ts` | root, path and source text | Memory | File changes reset folds. Edits prune missing IDs. App keeps the tracker alive when hidden. |
| Report and progress | `app/desktop/src/App.tsx::loadResearchStatus` | [Status flow](flows.md#research-status) | Project Markdown | First open and Refresh. Request ID filters progress. |
| Split preferences | App | `app/desktop/src/lib/layout.ts` | WebView localStorage | Drag end, keys or reset. CSS variables preview drag moves. |
| Backend phase, snapshot, diagnostics, active `SessionCreatedDto` | `App.tsx` (`useReducer(backendReducer)`) | Rust `BackendSupervisor` + Python `runtime.diagnostics` / `session.*` | No (re-queried per launch/generation) | `dispatch` (`app/desktop/src/backend.ts::backendReducer`) |
| Selected conversation, draft, passage comments, active/submitted turn, Stop state, retry target | `App.tsx` (`conversation` + `conversationRef` via `applyReducerOnce`) | React memory during turn; reconciled with v3 JSON after turn/restart | Drafts/comments: memory only (`resumeDraftRef` across soft restart); turns: v3 JSON | `applyConversation` (`app/desktop/src/conversations.ts::conversationReducer`) |
| Pending approval & live request owners (`turn`, `document`, `citation`) | `App.tsx` (`approval` + `approvalRef`) | Python `approval.required` events + active `TrackedCall.requestId`s | No (60 s TTL, memory only) | `commitApproval` via `app/desktop/src/lib/approvalOwner.ts` |
| Opened project, `sessionList`, paged `transcript`, `liveTurns`, `selectionPreview` | `App.tsx` (`useState` + `projectRef`, `projectEpochRef`) | Python `workspace.select`, `session.list`, `session.transcript` | `RESEARCH.md` & `<historyDirectory>/conversations/*.json` (never auto-reopened on cold start) | `chooseProject`, `loadHistory`, `selectConversation`, `loadOlder`, `sendTurn` |
| Open document buffer, baseline, dirty state, `documentConflict`, Undo target | `App.tsx` (`documentValue`, `documentRef`, `documentBaselineRef`) | Disk on `document.open`/`save`/`apply`; Monaco buffer while editing | Explicit `Save` / approved `document.apply` writes UTF-8 file | `openDocument`, `updateDocument`, `saveDocument`, `applyDocumentOperation`, `resolveDocumentConflict` |
| Editor font size (`10`-`28` px, default `16` px) | `DocumentEditor.tsx` (`editorZoom.ts`) | WebView `localStorage["research-agent.editorFontSize"]` | Yes (`localStorage`, fallback `16` px) | `Ctrl/Cmd` + `=`/`+`/`-`/`0` keybindings in `DocumentEditor.tsx` |
| Citations inspect report, preview segments, export status, expanded toggle | `CitationPanel.tsx` local `useState` (`citationEntries` lifted to `App.tsx`) | Python `bibliography.*` (project library + `RESEARCH.md` `citationStyle`) | the project library, `RESEARCH.md`, exported files; `expanded` resets per file | `refresh` (on `refreshToken` / `document.path`), `setStyle`, `renderPreview`, `runExport`, `add`, `remove` |
| Writing requirements of the open document: saved view, unsaved draft, read/save issues | `createWritingStore` (`app/desktop/src/lib/writingStore.ts`), read with `useSyncExternalStore` in `App.tsx`; `writingOpen` in `App.tsx` | Python `document.get_writing` (`writing_spec.py::WritingSpecStore`) | `<historyDirectory>/writing/*.json` on `Save`, `Pause`/`Resume`, `Clear`; the draft is memory only | Pure transitions in `app/desktop/src/lib/writing.ts`; `follow` re-reads when the document changes or a turn ends |
| Proposed requirements, document analysis or new-document draft, with the author's edited text | `writingProposal` in `App.tsx` | `session.turn` result `writingProposal` / `writingAnalysis` / `writingDocument`, set by `sendTurn` when the submission carried `writingAction.kind` `propose` / `analyze` / `draft` | None; memory only | Pure functions in `app/desktop/src/lib/writingProposal.ts`; shown only in its conversation. `proposalUnusable` blocks it for another document, and an analysis also once the text or the saved requirements changed |
| Extension preview/apply state machine | `useExtensions` (`app/desktop/src/hooks/useExtensions.ts`) | Python `extensions.preview` / `extensions.apply` + `session.extensionRevision` | Managed copies + registry under `app/tool/` on `Apply` | Pure transitions in `app/desktop/src/lib/extensionFlow.ts` |
| Operation correlation (`generation`, `projectEpoch`, `Symbol`) | `App.tsx` refs (`workspaceOperation`, `documentOperationRef`, `turnOwnerRef`, `exclusiveOwnerRef`) | Rust `snapshot.generation` + local `projectEpochRef` | No | `captureOwner`, `beginWorkspaceOperation`, `beginDocumentOperation`, `invalidateOperations` |

## Controls and actions

| Control | Location | Handler | Effect / backend call | Enabled when | Busy / error behavior |
|---|---|---|---|---|---|
| Activity icons | ActivityBar | `selectSidebarView` | Same toggles collapse, different expands | Outside Delete | No refresh |
| Refresh | ResearchStatusView | `loadResearchStatus` | `research.status` | Project, `canManageConversations`, idle | Keeps prior report, shows batch number or retry alert |
| Separators | ColumnResizer | App drag/step/reset | Drag, Left/Right (16 px), Home/End, double-click reset | Visible split | Sidebar 160-420 px, document ratio 0.2-0.8 subject to available width |
| `Open project` / `Switch project` | `Sidebar.tsx` | `App.tsx::showProjectChooser` | Opens `ProjectChooser` (blocks with `DOCUMENT_CONFLICT` if conflict open) | `idle && lifecycleReady && diagnostics !== null` | Disabled during turns, approvals, or workspace ops |
| `Choose project folder...` / `Open` / `Initialize` | `ProjectChooser.tsx` | `App.tsx::chooseProject` | `api.pickProject` -> `api.workspaceSelect` (`inspect` / `open` / `initialize`) -> `loadResearchStatus` and `loadHistory` | `!busy`, draft-discard checked if `hasDraft`, history inspected | Shows `<busyLabel>...` and `.dialog-error` inside modal |
| `New conversation` | `Sidebar.tsx` | `App.tsx::createSession` | `window.confirm` if unsent draft -> `api.sessionCreate` | `canCreateSession && !turnActive` | Header shows `Creating conversation`; errors go to `RecoveryNotice` |
| Conversation row / `Load more` / `Load older turns` | `Sidebar.tsx`, `Transcript.tsx` | `selectConversation`, `loadMoreSessions`, `loadOlder` | `selectConversationWithPreview` (`session.transcript` + `session.select`), `api.sessionList`, `api.sessionTranscript` | `!lifecycleBlocked` (`status === "ready"`) | Preview shows `aria-busy="true"`; preserves scroll offset on `Load older` |
| Sidebar right-click `Rename` / `Delete` | `ConversationDialogs.tsx` | `renameConversation`, `deleteConversation` | `api.sessionRename` (`<= 256` B); `Delete` stops active same-session turn (`api.sessionStop`) then `api.sessionDelete` | `Rename`: idle + saved row; `Delete`: idle or targets running conversation | `Saving...` / `Stopping...` / `Deleting...`; errors render in `.dialog-error` |
| `Start` / `Restart` / `Shut down` | `Sidebar.tsx` | `App.tsx::runLifecycle` | `api.start`, `api.restart` (captures `resumeSelection` + `resumeDraft`), `api.shutdown` | `Start`: stopped & idle; `Restart`: running or crashed/degraded (or `stopRecovery`); `Shut down`: idle & running | `TransitionState` spinner; crash/degraded shows `RecoveryNotice` |
| `•••` -> `Open file...` / `Save` (`Ctrl+S`) / `Undo` | `DocumentPane.tsx`, `DocumentEditor.tsx` | `openDocument`, `saveDocument`, `applyDocumentOperation` | `api.pickDocument` -> `api.documentOpen`; `api.documentSave`; `api.documentApplyTracked({undoOfCallId})` | Open: project open & idle; Save: file open & `!documentBusy`; Undo: `lastDocumentAction !== null` & idle | Header shows `Working...`; conflicts open `DocumentConflictPanel`; errors in `.document-error` |
| Editor zoom (`Ctrl/Cmd` + `=`, `-`, `0`) | `DocumentEditor.tsx` | `zoom("in" \| "out" \| "reset")` | Updates Monaco `editorFontOptions` (`lineHeight: 0`) + writes `localStorage` | Editor focused | Clamps to `10`-`28` px; ignores storage errors |
| `Add comment` (`Ctrl/Cmd+Alt+Enter`) / `Comment on selection` | `DocumentEditor.tsx`, `App.tsx` | `addDocumentReference`, `addChatReference` | Captures UTF-16 range + SHA-256 into `conversation.draftReferences` & opens `AnnotationComment` | Active conversation, `idle`, `!chooserOpen`, non-empty selection | Cross-message selection sets `referenceIssue` |
| `Style` / `Preview` / `Export` / `Refresh` | `CitationPanel.tsx` | `setStyle`, `renderPreview`, `runExport`, `refresh` | `bibliography.set_style`, `bibliography.render` (MD only), `bibliography.export` (`docx`, `bime_docx`, `markdown`), `bibliography.inspect` | `Style`/`Export`: `!writesDisabled && working === null` (MD only for Preview/Export) | Shows `Saving style...` / `Formatting...` / `Exporting...` / `Checking...`; errors in `.document-error` |
| `Writing` / `Edit` / `Save` / `Pause` / `Clear` | `DocumentPane.tsx`, `WritingPanel.tsx` | `setWritingOpen`, `WritingStore` methods; `Add to Writing` beside `Comment on selection` (`App.tsx::addChatToWriting`) only fills the draft | `document.get_writing`, `document.save_writing`, `document.clear_writing`, each write with the version it was read at | Saving needs an idle app; typing does not | `Saving…` and status line; a newer saved version is shown beside the draft and never overwritten without `Continue with my draft` |
| `Propose requirements` / `Try a passage` / `Draft new document` / `Analyze document` | `Composer.tsx::WritingActions`, `WritingPanel.tsx`, `WritingProposalCard.tsx` | `App.tsx::startWritingAction` → `sendTurn(writingAction)`; `addProposalToWriting` only fills the `Writing` draft; `createDocument` stores the drafted file | `session.turn` with `submittedContext.writingAction`; `document.create` (registers the `"document"` approval owner) | Idle app; off while the draft starts with `/` | Normal turn display; answers are labelled by `WritingResultNote` |
| `Verify and add` / `Remove` / `Line N` | `CitationPanel.tsx` | `add` (`App.tsx::requestCitationAdd`), `remove`, `jump` | `api.bibliographyAddTracked` (registers `"citation"` approval owner); `window.confirm` -> `api.bibliographyRemove`; selects UTF-16 range | `!writesDisabled` (`Verify and add` requires non-empty input) | `Verifying...`; stale positions prompt `Refresh` |
| Composer `Thinking` / `Permission` | `ComposerControls.tsx` | `updateThinkingMode`, `updatePermissionMode` | `api.sessionSetThinking`, `api.sessionSetPermission` | `!lifecycleBlocked` (frozen during active turn) | Header shows `Updating session controls`; errors go to `RecoveryNotice` |
| Composer `Send` (`Enter`) / `Stop` / `Retry Stop` | `Composer.tsx`, `StopFailureNotice` | `sendTurn`, `stopTurn` | `api.workspaceSelect(inspect)` -> `api.sessionTurnTracked`; `api.sessionStop` | `Send`: non-blank text, `!lifecycleBlocked`, matching retry controls; `Stop`: `!stopping` | `Send` swaps to `Stop` / `Stopping...`; failed Stop shows `StopFailureNotice` |
| `Deny` / `Approve` / `Stop` | `ApprovalDialog.tsx` | `resolvePendingApproval`, `stopTurn` | `api.approvalResolve` (attaches `documentContext` for `document.apply` / `document.undo`); auto-denies at `expiresAt` | `!approvalResolving && stopRequest === null` | Focuses `Deny` on open, restores composer focus on resolve |
| Extension `Preview` / `Approve\|Deny` / `Apply` / `Restart` | `ExtensionPanel.tsx` | `previewExtensions`, `decideBinding`, `applyExtensions`, `restartForExtensions` | `api.extensionsPreview`, `api.extensionsApply`, `runLifecycle("restart")` | `!busy`; `Apply` requires every MCP binding decided under Ask | Phase status text; `.extension-error` with retry/recover buttons |

## Styling system

Import nine sheets in `app/desktop/src/main.tsx` order, with no CSS `@import`.

1. `app/desktop/src/styles.css` owns shell tracks, activity rail, sidebar fallback and collapsed grid.
2. Under `app/desktop/src/styles/`, load `workspace.css`, `sidebar.css` (including research), `conversation.css`, `dialogs.css`, `responsive.css` (single-column shell at <=760 px).
3. `app/desktop/src/styles/document.css` owns the document/conversation grid (300 px minima, 6 px divider, 1.05fr/1fr defaults, stacked at <=1050 px).
4. `app/desktop/src/styles/layout.css` styles the rail and hides the respective handles at those breakpoints. `app/desktop/src/styles/outline.css` styles the tree. Neither defines the grids.

- **Typography & zoom (`INV-021`, `app/desktop/tests/styles.test.ts`):** Root `font-size: clamp(1rem, calc(0.75rem + 0.35vw), 1.3125rem)`; `.citation-panel` is `0.95rem` (notes `0.9rem`, never `< 0.9rem`); Monaco uses `16px` default (`10`-`28px`, `lineHeight: 0` in `app/desktop/src/editorZoom.ts`).
- Window defaults to 1080x720, minimum 720x560 (`app/desktop/src-tauri/tauri.conf.json`).

## Interaction conventions

- **Outline navigation** — `app/desktop/src/lib/outline/keyboard.ts` handles arrows, Home/End and Enter within the tree. `OutlineView` uses roving tab focus and subscribes to `app/desktop/src/lib/outline/tracking.ts` via `useSyncExternalStore`. Cursor and frame-throttled scroll events update the active heading. A jump guard suppresses its own scroll feedback.
- **Stale click** — `performOutlineClick` reparses changed text synchronously. If the ID vanished or its ancestry is ambiguous in either tree, refresh only. Otherwise the editor handle positions, reveals and focuses without selecting text (`INV-036`). `app/desktop/src/lib/outline/tree.ts` IDs encode normalized title, level and sibling occurrence along the path.
- **Editor setup** — `app/desktop/src/DocumentEditor.tsx` loads local worker, Markdown, `app/desktop/src/monacoFeatures.ts` and suggestController before model creation. `app/desktop/src/lib/latexLanguage.ts` registers a local Monarch grammar for TeX. `app/desktop/src/editorZoom.ts::editorSuggestionOptions` enables string suggestions and disables generic word suggestions. See `ASM-025` for native checks.
- **Dialogs (`app/desktop/src/components/Modal.tsx::ModalDialog`, `lib/interaction.ts::dialogKeyDecision`):** Shared backdrop + `role="dialog"`. `modal={true}` traps `Tab`/`Shift+Tab` inside `focusSelector`; `Escape` dismisses when `dismissible` (`!busy`). `ApprovalDialog` focuses `Deny` first and switches to non-modal (`modal={false}`, `pointer-events: none` backdrop) when a document is open or `approval.operation` is set so the editor stays reachable; `Escape` still denies, while backdrop clicks do not.
- **Menus (`app/desktop/src/hooks/useDisclosureMenu.ts`, `DocumentPane.tsx`, `ConversationDialogs.tsx`):** `ThinkingControl` and `ExportMenu` share `useDisclosureMenu` (close on disable or outside blur, focus initial item on open, close + focus trigger on `Escape`). `DocumentHeader` `<details>` mirrors blur/Escape close; `ConversationMenu` clamps `(left, top)` to the viewport and restores row focus on `onClose`.
- **Confirmations:** `Delete conversation` uses `DeleteConversationDialog` (`ModalDialog` with `inert` background); discarding unsaved edits/drafts and `CitationPanel` `Remove` use `window.confirm` (`citations.ts::removeConfirmation` warns sibling files are unchecked).
- **Keyboard & IME (`INV-022`, `app/desktop/src/lib/composer.ts`):** `Shift+Enter` adds a newline; IME composition (`isComposing`, plus `keyCode === 229` in `Annotation.tsx` and `RenameConversationDialog`) never submits; open `/` or `@` menus trap `ArrowUp`/`ArrowDown`/`Enter`/`Escape`; plain `Enter` submits `Composer` and collapses `AnnotationComment`.
- **Safe content & links (`INV-017`):** `SafeContent.tsx` and `CitationText.tsx` build React element arrays (never `dangerouslySetInnerHTML`) and gate links through `safeExternalUrl` (`http:`/`https:` without credentials).

## UI constraints and debt

- `app/desktop/src/App.tsx` coordinates workspace operations and the editor handle. Keep mount-independent state there. See `PLAY-007`.
- **CSS & IME gaps:** WSLg Chinese input is unsupported (`README.md`). `.approval-context`, `.file-open-dialog`, and `.bash-permission-control` keep historical class names; `.annotation-comment` uses fixed `13px` (`INV-021`); `Composer.tsx` omits the `keyCode === 229` IME fallback (`INV-022`).
- **WSLg WebKitGTK & SSR boundary (`ASM-025`):** WSLg D3D12 requires `GALLIUM_DRIVER=d3d12` + `WEBKIT_DISABLE_DMABUF_RENDERER=1` (`main.py::_desktop_environment`). `npm test` uses Node SSR without a live browser layout engine or Monaco worker ([verification](verification.md#coverage-gaps)).
