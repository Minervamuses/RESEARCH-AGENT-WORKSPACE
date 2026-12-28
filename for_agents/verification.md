# Verification

<!-- for_agents: verified=af86c77 date=2026-12-28 -->

> Rechecked for the 2026-12-28 rework ([scope](README.md#freshness)).

## Commands

Run all commands on Linux/WSL inside the Conda `app` environment (`conda activate app` or `conda run -n app ...`).

| Command | Covers | Runtime | Side effects / caveats |
|---|---|---|---|
| `cd app && poetry run pytest -q -p no:cacheprovider` | Full Python suite: Agent, Desktop service/protocol, Citation, Skills, Extensions, MCP, and the index | ~2 min; ten shards in parallel ~25 s | Spawns local Node, Pandoc, and `bime_word` subprocesses; isolates its state in `app/tests/conftest.py`; needs writable `/tmp` |
| `cd app && poetry run pytest tests/<module>.py -q` | One subsystem | 0.2-8 s | Same as above |
| `cd app/desktop && npm test` | Type check of app and tests, then every file in `app/desktop/tests/`: DTO parity, `api.ts`, reducers, stores, SSR renders, CSS checks | ~12 s | Does not exercise native WebKitGTK or Monaco workers |
| `cd app/desktop && npm run build` | App type check + bundle | ~5 s | Overwrites git-ignored `app/desktop/dist/` |
| `cd app/desktop/src-tauri && cargo test --locked` | Supervision, EOF, picker, framing | <1 s warm | Requires active Conda `app`; spawns test Python children |
| `cd app/vendor/bime-word && sha256sum -c manifest.sha256` | Vendored `bime_word` is byte-identical (`INV-029`) | <0.1 s | Read-only |
| `PYTHONDONTWRITEBYTECODE=1 python app/vendor/bime-word/scripts/bime_word.py doctor` | `python-docx`, `lxml`, `pandoc`, and font readiness for BIME Word export | ~1 s | Pass `PYTHONDONTWRITEBYTECODE=1` to avoid `__pycache__` inside the vendor tree |
| `cd app && python scripts/grill_eval.py --cases tests/fixtures/grill/cases.example.json --out /tmp/grill-dry --dry-run` | Offline `@grill` harness smoke check | ~2 s | **Never** pass `--live` without explicit user approval (paid model calls) |
| `cd app && python -B scripts/scan_cost.py /tmp/scan-bench` | Time to open a project and list conversations | ~10 s | Writes only to the given folder |
| `cd app/vendor/web-search-mcp && node tests/test-search-result-retention.mjs` | Vendored Web Search MCP offline checks (`tests/*.mjs`) | ~2 s | Needs built `app/vendor/web-search-mcp/dist/` |
| `cd app && poetry build` | Wheel and sdist in `app/dist/` | ~3 s | Writes git-ignored `app/dist/` |

## Change-type matrix

| Change | Minimum checks | Before merge | Manual / GUI checks |
|---|---|---|---|
| Protocol v1 method or DTO (`PLAY-001`) | `pytest tests/test_desktop_protocol_contract.py -q`, `npm test` (`protocol_types.test.ts`, `api.test.ts`) | Full `pytest`, `npm run build`, `cargo test --locked` | Exercise the action in the Tauri window if UI-visible |
| Desktop UI control, menu, or approval owner (`PLAY-002`) | `npm test` (`interaction.test.ts`, `approvalOwner.test.ts`, `conversations.test.ts`) | `npm run build`, `pytest tests/test_project_permissions.py -q` | Tab focus loop, `Escape` dismiss, IME Enter, Ask modal/non-modal behavior in WSLg |
| Sidebar (`PLAY-007`) | Both focused commands above for status, Node for outline | `npm run build` | Check hide/reopen, split reset, stale clicks and citations. First open with history can incur charges. |
| Desktop panel, dialog, zoom, or CSS (`PLAY-003`) | `npm test` (`styles.test.ts`, `editorZoom.test.ts`, `citation_preview.test.ts`) | `npm run build` | WSLg visual check at narrow (`<=760px`) and wide viewports, Monaco 28px CJK/English line height |
| Built-in Skill or agent tool (`PLAY-004`) | `pytest tests/test_skills.py tests/test_tool_inventory.py tests/test_tool_access_matrix.py tests/test_inline_skills.py -q` | Full `pytest` (plus `grill_eval.py --dry-run` if touching `grill`) | Live model check only with user approval |
| Project metadata, conversation schema, or context trimming (`PLAY-005`) | `pytest tests/test_conversation_repository.py tests/test_desktop_conversations.py tests/test_document_history_replay.py tests/test_document_edit_compaction.py tests/test_document_measure.py -q` | Full `pytest`, `npm test` | Open existing project, run multi-edit turn, close file and send follow-up turn |
| Bibliography, CSL preview, Pandoc, or `bime_word` export | `pytest tests/test_citation_library.py tests/test_citation_project_library.py tests/test_citation_csl_render.py tests/test_citation_appendix17.py tests/test_desktop_bibliography.py tests/test_desktop_citation_keys.py -q`, `npm test` | Full `pytest`, `sha256sum -c manifest.sha256` | Open `.bime.docx` in Microsoft Word, update all fields (TOC Roman `i, ii` vs body `1`), check pagination |
| Stop, Retry Stop, session lifecycle, or MCP | `pytest tests/test_desktop_document_service.py tests/test_bash_tool.py tests/test_mcp.py tests/test_session_persistence.py -q` | Full `pytest`, `cargo test --locked` | Stop an active turn and verify immediate follow-up turn |
| Project index or search | `pytest tests/rag/ -q` | Full `pytest` | `/index` with a live Ollama `bge-m3` if retrieval logic changed |
| Dependencies or vendored code (`PLAY-006`) | `poetry check`, `pytest tests/test_extension_packaging.py -q`, `sha256sum -c manifest.sha256` | All 4 suites (`pytest`, `npm test`, `npm run build`, `cargo test --locked`) | Launch `python main.py --rebuild` |

## Coverage gaps

- **Native UI** (`ASM-025`, `ASM-037`). Node SSR cannot verify Monaco popup, focus, colors, WebKitGTK layout or Word pagination. WSLg Chinese input remains unsupported (`README.md`).
- **Live `@grill` argument-checking quality (`ASM-036`).** `test_grill_skill.py` and `test_grill_eval.py` test tool masking and report schema with `DryRunModel`; live reconstruction fidelity, false-positive rate on sound passages, and multi-turn sycophancy await user-authorized `grill_eval.py --live` runs on real passages outside the repo.
- **Exception-path log redaction & thinking telemetry (`INV-028`, `FAIL-036`).** No test drives `ToolInvocationError` kwargs or large provider error payloads through `desktop-backend.log` to prove zero leakage, and extended-thinking rewrite/aggregator/reviewer/repair calls are not wrapped by `TurnTimingTrace`.
- **Boundary & limit edges (`ASM-024`).** `4,096`-turn / `10,000`-entry limits and `.gitignore` / relative-link hygiene (`INV-029`) have no automated regression tests.

## Environment notes

- **Conda + Poetry (`INV-001`).** Always run inside Conda env `app`; `app/poetry.toml` sets `virtualenvs.create = false`. Never run `pip install`, `python -m venv`, or system `python3` for `app/` packages.
- **No linter, formatter, or CI.** None is configured (`AGENTS.md`); `npm run build` type checks the app, `npm test` the app and its tests.
- **Crash tests.** `app/tests/test_desktop_crash_recovery.py` kills and restarts the real backend (`tests/support/crash_server.py` scripts only the model). `web-search-mcp` Chromium tests need a writable `/tmp`.
- **User data & paid APIs.** Never point tests at `app/store/`, `cite/`, or real research folders, and never invoke the Gemini API or OpenRouter (including via first project open, Refresh or `grill_eval.py --live`) without explicit user consent.
