# System Map

<!-- for_agents: verified=af86c77 date=2026-12-28 -->

> Rechecked for the 2026-12-28 rework ([scope](README.md#freshness)).

## Summary

```text
python main.py [--dev | --rebuild]
  └─ Tauri WebKitGTK window (React + Monaco + CitationPanel) [app/desktop/src/App.tsx]
       ├─ pick_project / pick_document ──> powershell.exe + Win32 foreground dialog
       └─ backend_* + research-agent://backend-event [app/desktop/src-tauri/src/backend.rs]
            └─ NDJSON stdin/stdout protocol v1 [app/desktop/protocol/v1/contract.json]
                 └─ python -m agent.desktop.server [app/agent/desktop/server.py]
                      └─ DesktopService [app/agent/desktop/service.py]
                           ├─ project.py (RESEARCH.md + history scan)
                           ├─ research_status.py (saved turns -> RESEARCH-STATUS.md)
                           ├─ DocumentWorkspace (.md / .markdown / .tex)
                           ├─ ChatSession (LangGraph / FusionOrchestrator)
                           │    ├─ ConversationRepository (schema v4 JSON)
                           │    ├─ document_context.py (trimmed model replay)
                           │    ├─ Skills (app/skills/*) + Extensions (app/tool/*)
                           │    ├─ MCP (web_search Chromium per call, drop-ins)
                           │    └─ RAG (app/rag/*: one index per project)
                           └─ skills/citation/* (project bibliography, Pandoc) + bime_export.py (bime_word)

CLI path: python -m agent.cli.chat ──> ChatSession (task-only citations, no project workspace)
```

One Linux/WSL research workflow at a time (`AGENTS.md`, `INV-035`). See [entry points](README.md#system-in-brief) for packaging, bibliography and history.

## Components

| Component | Responsibility | Main anchors | Talks to | Notes |
|---|---|---|---|---|
| Root launcher | Check release binary mtime against desktop inputs, rebuild via Tauri CLI when stale, set WSLg D3D12/WebKit env, launch binary | `main.py::main`, `main.py::_release_is_current` | `npm`, Tauri binary | Skips Conda validation (`INV-001`) |
| Rust/Tauri host | Window shell, Tauri commands, single Python child generation supervisor, 500 ms stdout-EOF crash grace, protocol framing check, Win32 foreground pickers | `app/desktop/src-tauri/src/lib.rs::run`, `app/desktop/src-tauri/src/backend.rs::BackendManager`, `app/desktop/src-tauri/src/protocol.rs::parse_protocol_value` | React WebView, Python `server.py`, `powershell.exe` | `backend.rs` combines supervision, stderr rotation, framing reader, and Windows pickers |
| React desktop UI | Activity bar, resizable panes, outline, status, chat and citations | `app/desktop/src/App.tsx::App`, `app/desktop/src/api.ts::createApi` | Rust bridge | [UI owners](ui-architecture.md#state-ownership) |
| Protocol v1 layer | Single wire vocabulary, Python schema/exit redaction, TS request check + ID echo | `app/desktop/protocol/v1/contract.json`, `app/agent/desktop/protocol.py::validate_message`, `app/desktop/src/protocol.ts` | Rust `protocol.rs`, `DesktopServer`, `api.ts` | Python validates results; `npm test` checks TS DTO parity (`PLAY-001`) |
| Desktop NDJSON server | Async stdin reader, bounded `ProtocolWriter` queue (1,024), per-request event sequencing, single terminal result, incident catch-all | `app/agent/desktop/server.py::DesktopServer`, `app/agent/desktop/server.py::ProtocolWriter`, `app/agent/desktop/server.py::RequestContext` | Rust pipes, `DesktopService`, `diagnostics.py` | A closed stdin is the only way it ends: requests are cancelled, a running turn is saved as interrupted |
| Desktop service & ops | Dispatch, one admission table, Stop, approvals, edits and bibliography | `app/agent/desktop/service.py::DesktopService`, `app/agent/desktop/turn_ops.py`, `app/agent/desktop/document_ops.py`, `app/agent/desktop/bibliography_ops.py`, `app/agent/desktop/approvals.py` | Project, session and citation services | `METHOD_CLASS` says what may run beside what; `_research_status` runs as its own job |
| Research Status | Project report saved after every batch, evidence, positions and gaps | `app/agent/desktop/research_status.py`, `app/agent/desktop/research_status_prompt.md` | ConversationRepository, structured model | Independent of ChatSession and its context window |
| Project & document workspace | Parse/update `RESEARCH.md` metadata, scan project conversation history, contain `.md`/`.markdown`/`.tex` paths (`<= 1 MiB`), version-check saves/applies/undos | `app/agent/desktop/project.py::inspect_project`, `app/agent/desktop/project.py::open_project_history`, `app/agent/desktop/documents.py::DocumentWorkspace` | `ConversationRepository`, local filesystem | `LEGACY_CATALOG_FILENAME` (`desktop-projects.json`) tolerated on init, never read or written |
| Agent session & graph | Turn lock, `TurnOptions`, prompt-first persistence, Skill activation, `READ_ONLY_DOCUMENT_SKILLS`, LangGraph tool loop, response repair, single finalizer | `app/agent/session.py::ChatSession`, `app/agent/graph.py::build_graph`, `app/agent/document_context.py::replay_history_inputs`, `app/agent/local_work.py::LocalWorkScope` | `ConversationRepository`, `PolicyToolNode`, `FusionOrchestrator`, `TurnTimingTrace` | `last_tool_calls` is process-local; nothing else about a turn lives outside the conversation file |
| Conversation store | v4 JSON with each document text once, v3 read, SHA-256 prechecks, history scan, 10-turn context window | `app/agent/conversations/repository.py::ConversationRepository`, `app/agent/conversations/models.py::ConversationDocument`, `app/agent/conversations/packing.py::TextTable` | `<historyDirectory>/conversations/*.json` | `models.py::validate_submission` is the only copy of the submission rules. Rejects v1/v2 (`INV-006`) |
| Tool, Skill & extension runtime | Base tool inventory, global vs skill-scoped tool resolution, `PolicyToolNode` admission/consent, `app/skills/*` loader, drop-in preview/apply + ZIP installer | `app/agent/tools/inventory.py::BASE_TOOL_DOCS`, `app/agent/tools/access.py::resolve_tool_access`, `app/agent/tools/policy_node.py::PolicyToolNode`, `app/agent/skills/runtime.py::SkillRuntime`, `app/agent/extensions/manager.py::ExtensionManager` | Built-in Skills, `app/tool/*`, MCP tools | Built-in Skills: `citation`, `grill`, `research-writting`, `skill-installer`. The prompts for research status and extended thinking are not Skills |
| Extended thinking | Multi-stage rewrite, parallel read-only proposers (quorum 2), aggregation, review, and repair | `app/agent/thinking/orchestrator.py::FusionOrchestrator`, `app/agent/llm/thinking.py` | OpenRouter, `ChatSession` (`TurnHost`) | Forced off (`normal`) on document, Citation, and installer turns |
| MCP & Web Search | MCP tool discovery once per run of the app, 15 s startup-bounded and per-call `/proc`-reaped Playwright Chromium Google search | `app/agent/mcp.py::load_mcp_tools_with_families`, `app/agent/mcp.py::_bounded_web_search`, `app/vendor/web-search-mcp/` | Node, Chromium, Google, drop-in MCP servers | Vendored server runs as isolated stdio child, never imported by Python |
| Citation & export engine | Provider discovery, authority verification (`doi.org`, arXiv, `proceedings.neurips.cc`), task registry + `[[cite:...]]` gate, CSL-JSON library, citekey parser, Pandoc + `bime_word` export | `app/skills/citation/service.py::CitationService`, `app/skills/citation/library.py::write_atomic`, `app/skills/citation/csl_render.py::render`, `app/agent/desktop/bime_export.py::run_bime_convert`, `app/vendor/bime-word/` | Crossref, DataCite, OpenAlex, `doi.org`, arXiv, NeurIPS, Pandoc, `bime_word.py` | Desktop saves use the configured project library. CLI verification stays in memory. |
| RAG subsystem | One index per project: compare files, summarize new folders, chunk, embed with Ollama `bge-m3` into Chroma, record file versions; search, explore, read around a chunk | `app/rag/index.py::plan_index`, `app/rag/index.py::apply_index`, `app/rag/api.py::search`, `app/rag/config.py::RAGConfig`, `app/agent/project_index.py` | Ollama, ChromaDB; the caller supplies the model | Must never import `agent` or `skills`, and never calls a model provider itself (`INV-003`) |
| CLI & eval scripts | Terminal chat loop (`--no-mcp`), offline/live `@grill` evaluation runner, scan benchmark | `app/agent/cli/chat.py`, `app/scripts/grill_eval.py`, `app/scripts/scan_cost.py` | `ChatSession`, `DesktopService` | `grill_eval.py` requires explicit `--dry-run` or `--live` |

## Ownership and boundaries

| Concern | Owner | Must not live in | Why / enforcement |
|---|---|---|---|
| Wire vocabulary & result validation | `app/desktop/protocol/v1/contract.json` + `app/agent/desktop/protocol.py` | Hand-copied schema tables in Rust or TS | Python validates outgoing events/results; Rust checks framing (`protocol.rs`); `app/desktop/tests/protocol_types.test.ts` checks TS DTOs (`INV-011`) |
| Credential redaction & safe UI errors | `app/agent/diagnostics.py::redact_text`, `app/agent/desktop/protocol.py::bounded_error_message` | Keyword-hiding filters in React | Python redacts secrets before truncating to 4,096 B at protocol exit; UI bounds display length (`MAX_UI_ERROR_CHARS = 320`) (`INV-017`, `INV-028`) |
| Persistent domain writes & path containment | Python (`ConversationRepository`, `project.py`, `DocumentWorkspace`, `library.py`, `bime_export.py`) | Rust `backend.rs` or React `app/desktop/src/*` | Rust pickers only map UNC paths; Python resolves symlinks, checks project-root containment, and writes atomically (`INV-015`, `INV-025`) |
| Canonical archive vs model prompt budget | `ConversationRepository` (full archive) vs `app/agent/document_context.py` (trimmed copy) | Mutating `ConversationTurn` or `AgentState["messages"]` in place | `replay_history_inputs` and `compact_edit_results` allocate copies only for LLM calls (`INV-034`) |
| Tool admission & side-effect consent | `app/agent/tools/access.py`, `PolicyToolNode`, `app/agent/desktop/approvals.py` | Individual tool implementations or React components | `ChatSession.tool_access_resolution` computes `effective_tools` (removing `document_edit` on `@grill`); `PolicyToolNode` gates execution (`INV-004`, `INV-018`, `INV-033`) |
| Top-level UI state vs presentation | Stores in `app/desktop/src/lib/` (`researchStore.ts`, `documentSession.ts`, `writingStore.ts`), read by `app/desktop/src/App.tsx`, which decides when an action may start | Direct `api.*` calls or stores inside `app/desktop/src/components/*` | Pass props/callbacks. The status store remembers which projects triggered the automatic update (`INV-035`) |
| Framework-neutral retrieval | `app/rag/*` | `app/agent/*` or `app/skills/*` imports inside `app/rag/` | Enforced by package boundary and `app/tests/rag/test_tools_contract.py` (`INV-003`) |
| Vendored tools | `app/vendor/web-search-mcp/`, `app/vendor/bime-word/` | Python imports, Skill discovery, or wheel packaging | Spawned as child processes only; `bime-word` verified against `app/vendor/bime-word/manifest.sha256` (`INV-019`, `INV-029`) |

## Where things live

| Concept or term | Anchor | Notes |
|---|---|---|
| Central model, thinking & extension limits | `app/agent/config.py::AgentConfig` | Subclasses `app/rag/config.py::RAGConfig` |
| System prompt & per-turn writing rules | `app/agent/session.py::SYSTEM_PROMPT` | Appended with project rules in `app/agent/desktop/project_ops.py::_ProjectOps._project_system_prompt` |
| Read-only document skills (`@grill`) | `app/agent/session.py::READ_ONLY_DOCUMENT_SKILLS` | Strips `document_edit` in `ChatSession.tool_access_resolution` |
| Turn cancellation & subprocess reaping | `app/agent/local_work.py::LocalWorkScope` | Paired with `app/agent/tools/bash.py::_stop_process_group` |
| Document snapshot & replay headers | `app/agent/document_context.py::SNAPSHOT_HEADER` | Also `FROZEN_REFERENCES_HEADER`, `HISTORY_SNAPSHOT_HEADER`, `OMITTED_SNAPSHOT_HEADER` |
| Same-turn `document_edit` compaction | `app/agent/document_context.py::compact_edit_results` | Called in `app/agent/graph.py::build_graph` (`_agent_requests`) |
| RPC admission | `app/agent/desktop/service.py::DesktopService._admit` | Add every new method to `METHOD_CLASS`; `app/desktop/src/lib/admission.ts::isIdle` is the matching rule for buttons |
| Exception-to-wire error mapping | `app/agent/desktop/errors.py::_ErrorMapping._map_exception` | Attaches incident IDs except `_SELF_EXPLANATORY_FAILURE_CODES` |
| `RESEARCH.md` metadata parser & surgical style update | `app/agent/desktop/project.py::_parse_metadata` | `update_project_metadata` splices only `citationStyle` |
| Derived project conversation scan | `app/agent/desktop/project.py::project_conversations` | Wraps `ConversationRepository.scan`, sorted oldest-first |
| Unknown new citation-key gate | `app/agent/desktop/document_ops.py::_DocumentOps._unknown_new_citation_keys` | Compares `Counter(keys_in(...))` before/after `DocumentWorkspace.candidate_text` |
| Bibliography location | `app/agent/desktop/project.py::project_citation_settings` | `RESEARCH.md` may override `references.json` with an in-project relative JSON path |
| CSL-JSON bibliography merge & key generator | `app/skills/citation/library.py::merge` | `<surname><year><titleword>[a..zz]`; `write_atomic` preserves JSON indent |
| Markdown/LaTeX citekey parser | `app/skills/citation/citekeys.py::find_citations` | UTF-16 offsets matching Monaco/Pandoc |
| Bundled CSL styles & Appendix 17 preprocessing | `app/skills/citation/styles/styles.json` | `app/skills/citation/csl_render.py::prepare_render_items` |
| NTU BIME Word export & Roman front-matter split | `app/agent/desktop/bime_export.py::run_bime_convert` | `split_front_matter` rewrites `word/document.xml` then re-audits |
| Authoritative arXiv & NeurIPS proceedings lookup | `app/skills/citation/authority.py::AuthorityRegistry` | Live `export.arxiv.org` and `proceedings.neurips.cc` |
| Provider choice by model id (`gemini:` or OpenRouter) | `app/agent/llm/factory.py::get_chat_model` | The prefix is part of the id; there is no global provider switch |
| Bounded retry clients (Gemini, OpenRouter) | `app/agent/llm/retry.py`, `app/agent/llm/gemini.py::bounded_genai_client`, `app/agent/llm/openrouter.py::bounded_sdk_client` | 600 s per attempt, `<= 2` retries on 5xx/network, 8 s max backoff |
| Redacted rotating logs & `turn_trace` telemetry | `app/agent/diagnostics.py::install_diagnostic_log` | `app/agent/observability.py::TurnTimingTrace`, `measure_document_context` |
| Typed frontend RPC & picker facade | `app/desktop/src/api.ts::createApi` | Enforces `echoedIdFields` (`projectId`, `sessionId`, `turnId`) |
| Approval live-owner state machine | `app/desktop/src/lib/approvalOwner.ts::receiveApprovalEvent` | Tracks turn, `document.apply` / `document.create`, and out-of-turn `bibliography.add` owners |
| Local outline and split panes | `app/desktop/src/hooks/useDocumentOutline.ts`, `app/desktop/src/lib/outline/index.ts`, `app/desktop/src/lib/layout.ts` | [Sidebar changes](change-playbooks.md#playbooks) |
| Editor font zoom (`10`–`28` px, default `16` px) | `app/desktop/src/editorZoom.ts::editorFontOptions` | Persisted in `localStorage["research-agent.editorFontSize"]` |
| Windows foreground folder/file picker | `app/desktop/src-tauri/src/backend.rs::WINDOWS_PICKER_SCRIPT` | Invoked by `run_windows_picker` (`pick_project`, `pick_document`) |

## External dependencies

| Dependency | Used for | Boundary anchor | Limits / failure notes |
|---|---|---|---|
| Gemini API | Research Status, main chat (`gemini-4-neon`), extension preview summary, `/index` folder summaries, optional `grill_eval.py --live` | `app/agent/llm/gemini.py::bounded_genai_client` | Reads `GEMINI_API_KEY` only; Neon needs a paid-tier project (429 otherwise). 10 s to connect, otherwise the same timeout and retries as OpenRouter (`ASM-001`, `ASM-006`, `ASM-034`) |
| OpenRouter HTTP API | Extended-thinking roles; any configured id without the `gemini:` prefix | `app/agent/llm/openrouter.py::bounded_sdk_client` | 600 s HTTP phase timeout, `<= 2` retries on 5xx/network (`ASM-001`, `ASM-034`) |
| Ollama (`bge-m3`) & ChromaDB | Embeddings and vectors under `<historyDirectory>/index` | `app/rag/embedder/ollama.py`, `app/rag/store.py::ChunkStore` | Required for `/index` and `rag_search`. Changing the embedding model or chunk size rebuilds the store |
| Bibliographic & authority APIs | Crossref, DataCite, optional OpenAlex, `doi.org` CSL-JSON, `export.arxiv.org`, `proceedings.neurips.cc` | `app/skills/citation/providers/net.py::fetch_with_retries`, `app/skills/citation/authority.py` | 25 s httpx timeout, 15 min search / 24 h DOI cache, 16 MiB NeurIPS index cap (`FAIL-024`, `ASM-001`, `ASM-037`) |
| Pandoc (`>=3,<4`) | Citation preview (`bibliography.render`) and `.docx`/`.md` export | `app/skills/citation/csl_render.py::find_pandoc` | Direct subprocess, `--sandbox` on readers, 60 s timeout, remote images unlinked (`INV-001`, `INV-032`) |
| Vendored `bime_word` 1.1.5 | NTU BIME Appendix 17 `.bime.docx` conversion and OOXML audit | `app/agent/desktop/bime_export.py::run_bime_convert`, `app/vendor/bime-word/scripts/bime_word.py` | 180 s timeout per subprocess; requires `python-docx`, `lxml`, Pandoc, and saved disk match (`ASM-037`) |
| Node + Playwright Chromium (`web_search`) | Per-call Google search & page extraction | `app/agent/mcp.py::_bounded_web_search`, `app/vendor/web-search-mcp/` | 15 s discovery cap, `<= 300 s` call cap, `/proc` SIGKILL reaping; no fallback engine (`FAIL-027`, `ASM-027`, `ASM-028`) |
| Windows WSL interop (`powershell.exe`, `wslpath`) | Native folder/file picker dialogs from WSLg | `app/desktop/src-tauri/src/backend.rs::run_windows_picker` | Uses Win32 `AttachThreadInput` + taskbar button; no timeout or manual path fallback (`ASM-026`) |
