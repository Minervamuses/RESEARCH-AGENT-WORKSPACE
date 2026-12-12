# Agent Atlas

<!-- for_agents: verified=0ee8ef9 date=2026-12-13 -->

> Repository knowledge for coding agents, maintained with the `infrastructure` skill. Verify a claim against code before relying on it; repository instructions outrank this folder.

## System in brief

Single-user Linux/WSL academic-writing workspace (`AGENTS.md`, `CLAUDE.md`) packaged in `app/pyproject.toml` (`agent`, `rag`, `skills`) inside Conda env `app` (`app/env/env-app.yml`).
`main.py` launches a Tauri v2 WebKitGTK app (`app/desktop/src/App.tsx`) whose Rust supervisor (`app/desktop/src-tauri/src/backend.rs`) runs one Python NDJSON server (`app/agent/desktop/server.py`, `app/agent/desktop/service.py`) over protocol v1 (`app/desktop/protocol/v1/contract.json`: 26 methods, 8 request events, 4 process events, 25 error codes).
A CLI (`app/agent/cli/chat.py`) shares `ChatSession` (`app/agent/session.py`), LangGraph (`app/agent/graph.py`), Skills (`app/skills/`), MCP (`app/agent/mcp.py`), and RAG (`app/rag/`).
- One project, selected conversation and turn at a time (`INV-035`). Conversation lists scan schema-v3 JSON (`app/agent/desktop/project.py::project_conversations`).
- The project bibliography defaults to `references.json` (`app/agent/desktop/project.py::project_citation_settings`).
- **First open can cost money.** `app/desktop/src/App.tsx::loadResearchStatus` can send saved turns to the model even with a hidden sidebar. The document outline stays local (`app/desktop/src/hooks/useDocumentOutline.ts`).
- Python validates wire payloads, Rust frames them and TypeScript checks echoed IDs (`INV-011`).

## Task router

| I want to... | Read | Open first in code |
|---|---|---|
| Add/change a desktop RPC method or wire field | `PLAY-001` ([playbooks](change-playbooks.md#playbooks)), [contracts](flows.md#contracts-across-boundaries), `INV-011` | `app/desktop/protocol/v1/contract.json` |
| Add a UI button, menu, shortcut, or Ask action | `PLAY-002` ([playbooks](change-playbooks.md#playbooks)), [controls](ui-architecture.md#controls-and-actions), `INV-018` | `app/desktop/src/App.tsx` |
| Edit Outline, sidebar controls or split panes | `PLAY-007` ([playbooks](change-playbooks.md#playbooks)), [navigation](ui-architecture.md#interaction-conventions) | `app/desktop/src/lib/sidebar.ts` |
| Trace status refresh, evidence, gaps or charges | [Research Status](flows.md#research-status), `INV-037`, `ASM-039` | `app/agent/desktop/research_status.py` |
| Change panels, dialogs, Monaco zoom, or CSS | `PLAY-003` ([playbooks](change-playbooks.md#playbooks)), [UI surfaces](ui-architecture.md#surfaces), `INV-021` | `app/desktop/src/styles.css` |
| Add/edit a Skill (`@grill`, `/citation`) or tool | `PLAY-004` ([playbooks](change-playbooks.md#playbooks)), [boundaries](system-map.md#ownership-and-boundaries), `INV-033` | `app/agent/session.py` |
| Change `RESEARCH.md`, v3 JSON, or context trimming | `PLAY-005` ([playbooks](change-playbooks.md#playbooks)), [flows](flows.md#flows), `INV-034` | `app/agent/document_context.py` |
| Touch bibliography, Pandoc preview, or `bime_word` | [flows](flows.md#flows), `INV-032`, `ASM-037` ([assumptions](failure-analysis.md#fragile-assumptions)) | `app/agent/desktop/bibliography_ops.py` |
| Debug Stop / Retry Stop, crashes, or open errors | [failure surface](failure-analysis.md#failure-surface), [defects](failure-analysis.md#active-defects), `INV-027` | `app/agent/desktop/turn_ops.py` |
| Work on RAG ingest, `/sync`, `/prune`, or search | [flows](flows.md#flows), `INV-003`, `FAIL-001` ([defects](failure-analysis.md#active-defects)) | `app/rag/api.py` |
| Investigate slowness, tokens, or scan cost | [cost model](performance.md#cost-model), `PERF-001` ([bottlenecks](performance.md#suspected-bottlenecks)) | `app/agent/observability.py` |
| Change dependencies or vendored tools | `PLAY-006` ([playbooks](change-playbooks.md#playbooks)), [verification](verification.md#commands), `INV-029` | `app/pyproject.toml` |

## Freshness

Scope below covers committed changes. Other sections are carried from `32cf47f`. Local edits to `app/skills/grill/SKILL.md` and untracked material are excluded.

| File | Verified at | Rechecked |
|---|---|---|
| `README.md` | `0ee8ef9` (2026-12-13) | Entry points and routing |
| `system-map.md` | `0ee8ef9` (2026-12-13) | Desktop ownership and library path |
| `flows.md` | `0ee8ef9` (2026-12-13) | Open, status, editor and contracts |
| `change-playbooks.md` | `0ee8ef9` (2026-12-13) | RPC, panels and editor |
| `invariants.md` | `0ee8ef9` (2026-12-13) | Desktop and evidence rules |
| `failure-analysis.md` | `0ee8ef9` (2026-12-13) | Status, retries and jumps |
| `verification.md` | `0ee8ef9` (2026-12-13) | 225 Python and 66 Node checks |
| `performance.md` | `0ee8ef9` (2026-12-13) | Scan, batch and outline costs |
| `ui-architecture.md` | `0ee8ef9` (2026-12-13) | Shell, sidebar and editor |

## Conventions

- Anchors are repo-relative: `path`, `path::Symbol`, or `path#config.key`. The `check` command fails when a tracked anchor no longer resolves.
- `(unverified: reason)` marks a claim not checked against code. `(measured YYYY-MM-DD)` marks a run result. `(inferred)` marks a reasoned but unconfirmed claim.
- IDs: `INV-` invariants, `FAIL-` open defects, `ASM-` fragile assumptions, `PLAY-` playbooks, `PERF-` suspected bottlenecks. IDs are stable; retired IDs are not reused.
- `briefs/` holds analyses for specific changes. Delete a brief once its change has landed and its corrections are folded into the atlas.
