"""MCP client loader for the agent.

Resolves MCP server launch specs and asks ``langchain_mcp_adapters`` to load
the merged tool list asynchronously. Web Search is a default capability when
its standard local installation is present; environment variables are only
optional runtime overrides (or an explicit disable), not an activation
requirement.

If an MCP server is disabled, missing, or misconfigured, the rest of the agent
still works with the local KB tools only.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shlex
import shutil
import signal
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from agent.paths import find_app_root

logger = logging.getLogger(__name__)

# Per-server stderr log policy: files are created 0600 before the server
# starts, rotate at 5 MiB keeping 3 rotated copies, and every run appends a
# timestamp/run-ID header so interleaved runs stay attributable.
MCP_LOG_MAX_BYTES = 5 * 1024 * 1024
MCP_LOG_KEEP_ROTATED = 3

# FU05: web_search discovery (start, initialize, list tools, cleanup) is capped
# at min(this, DEFAULT_TIMEOUT); each tool call keeps the full DEFAULT_TIMEOUT.
WEB_SEARCH_STARTUP_TIMEOUT_MS = 15000

# Every other server gets one cap for the same phase. It is longer because a
# first start may still download its package.
MCP_DISCOVERY_TIMEOUT_SECONDS = 60.0


@dataclass(frozen=True)
class MCPServerSpec:
    """Resolved stdio MCP server launch spec."""

    name: str
    command: str
    args: list[str]
    env: dict[str, str]
    family: str | None = None
    cwd: str | None = None
    sanitize_stdout: bool = True
    dropin: bool = False


def _parse_args(raw: str | None) -> list[str]:
    if not raw:
        return []
    return shlex.split(raw)


def _env_flag(name: str, *, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _default_web_search_entrypoint() -> Path:
    """Return the build output of the vendored server (see its README)."""
    return find_app_root() / "vendor/web-search-mcp/dist/index.js"


def _web_search_env() -> dict[str, str]:
    """Pass only settings implemented by the vendored web-search server."""
    env: dict[str, str] = {}
    for name, maximum in (
        ("MAX_CONTENT_LENGTH", 10000),
        ("DEFAULT_TIMEOUT", 300000),
        ("MAX_CONCURRENT_PAGES", 2**53 - 1),
        ("MAX_CONCURRENT_HTTP", 2**53 - 1),
    ):
        raw = os.environ.get(name)
        if raw is None:
            continue
        raw = raw.strip()
        if re.fullmatch(r"[0-9]+", raw) is None or not 1 <= int(raw) <= maximum:
            raise ValueError(f"Invalid {name}: integer between 1 and {maximum} required")
        env[name] = str(int(raw))
    headless = os.environ.get("BROWSER_HEADLESS")
    if headless is not None:
        headless = headless.strip().lower()
        if headless not in ("true", "false"):
            raise ValueError("Invalid BROWSER_HEADLESS: true or false required")
        env["BROWSER_HEADLESS"] = headless
    return env


def _web_search_spec() -> MCPServerSpec | None:
    if not _env_flag("AGENT_ENABLE_MCP_WEB_SEARCH", default=True):
        return None

    env = _web_search_env()
    command = os.environ.get("AGENT_MCP_WEB_SEARCH_COMMAND", "").strip()
    if command:
        return MCPServerSpec(
            name="web_search",
            command=command,
            args=_parse_args(os.environ.get("AGENT_MCP_WEB_SEARCH_ARGS")),
            env=env,
        )

    entrypoint = _default_web_search_entrypoint()
    node = shutil.which("node")
    if not entrypoint.is_file() or node is None:
        missing = []
        if not entrypoint.is_file():
            missing.append(f"entrypoint {entrypoint}")
        if node is None:
            missing.append("node executable on PATH")
        logger.warning(
            "Web Search MCP is enabled by default but %s is missing; "
            "skipping it. Build it with `npm ci && npm run build` in "
            "app/vendor/web-search-mcp, or set AGENT_ENABLE_MCP_WEB_SEARCH=0 "
            "to disable it explicitly.",
            " and ".join(missing),
        )
        return None
    return MCPServerSpec(
        name="web_search",
        command=node,
        args=[str(entrypoint)],
        env=env,
    )


def _github_spec() -> MCPServerSpec | None:
    if not _env_flag("AGENT_ENABLE_MCP_GITHUB", default=False):
        return None
    command = os.environ.get("AGENT_MCP_GITHUB_COMMAND")
    if not command:
        logger.warning(
            "AGENT_ENABLE_MCP_GITHUB is set but AGENT_MCP_GITHUB_COMMAND is empty; "
            "skipping GitHub MCP."
        )
        return None
    token = os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN", "")
    if not token:
        logger.warning(
            "AGENT_ENABLE_MCP_GITHUB is set but GITHUB_PERSONAL_ACCESS_TOKEN is empty; "
            "GitHub MCP will start without auth and likely refuse most calls."
        )
    toolsets = os.environ.get(
        "AGENT_MCP_GITHUB_TOOLSETS",
        "repos,pull_requests,issues,actions,context",
    )
    env = {
        "GITHUB_PERSONAL_ACCESS_TOKEN": token,
        "GITHUB_TOOLSETS": toolsets,
    }
    return MCPServerSpec(
        name="github",
        command=command,
        args=_parse_args(os.environ.get("AGENT_MCP_GITHUB_ARGS")),
        env=env,
    )


def resolve_mcp_specs(*, diagnostics: list[str] | None = None) -> list[MCPServerSpec]:
    """Collect default and explicitly configured MCP server launch specs."""
    specs = []
    for name, resolver in (("web_search", _web_search_spec), ("github", _github_spec)):
        try:
            spec = resolver()
        except Exception as exc:
            detail = f"mcp:{name}: resolve: {type(exc).__name__}: {exc}"
            logger.warning("%s", detail)
            if diagnostics is not None:
                diagnostics.append(detail)
            continue
        if spec is not None:
            specs.append(spec)
        elif _env_flag(
            "AGENT_ENABLE_MCP_" + name.upper(),
            default=name == "web_search",
        ) and diagnostics is not None:
            diagnostics.append(
                f"mcp:{name}: resolve: enabled but launch prerequisites are missing "
                "(entrypoint/node or configured command)"
            )
    return specs


def _mcp_log_dir(*, create: bool = True) -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    path = os.path.join(base, "agent-mcp")
    if create:
        os.makedirs(path, exist_ok=True)
    return path


def _describe_failure(exc: BaseException) -> str:
    """Type and message, plus up to three leaf causes of nested exception groups."""
    text = f"{type(exc).__name__}: {exc}"
    leaves: list[BaseException] = []
    pending = [exc]
    while pending:
        current = pending.pop(0)
        if isinstance(current, BaseExceptionGroup):
            pending[:0] = list(current.exceptions)
        elif current is not exc:
            leaves.append(current)
    if not leaves:
        return text
    causes = "; ".join(f"{type(leaf).__name__}: {leaf}" for leaf in leaves[:3])
    more = f" (+{len(leaves) - 3} more)" if len(leaves) > 3 else ""
    return f"{text} [causes: {causes}{more}]"


def _rotate_log(log_path: str) -> None:
    """Shift log -> log.1 -> ... -> log.N, dropping the oldest."""
    oldest = f"{log_path}.{MCP_LOG_KEEP_ROTATED}"
    if os.path.exists(oldest):
        os.unlink(oldest)
    for index in range(MCP_LOG_KEEP_ROTATED - 1, 0, -1):
        source = f"{log_path}.{index}"
        if os.path.exists(source):
            os.rename(source, f"{log_path}.{index + 1}")
    if os.path.exists(log_path):
        os.rename(log_path, f"{log_path}.1")


def prepare_stderr_log(log_path: str, *, run_id: str | None = None) -> str:
    """Create/rotate one server's stderr log before the server starts.

    The file exists with mode 0600 before any subprocess writes to it,
    rotates at 5 MiB (keeping 3 rotated copies), and starts each run with a
    timestamp/run-ID header. Returns the run ID for logging.
    """
    run_id = run_id or uuid.uuid4().hex[:12]
    try:
        if (
            os.path.exists(log_path)
            and os.path.getsize(log_path) >= MCP_LOG_MAX_BYTES
        ):
            _rotate_log(log_path)
        fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            header = (
                f"=== mcp run {run_id} started "
                f"{datetime.now(timezone.utc).isoformat()} ===\n"
            )
            os.write(fd, header.encode("utf-8"))
        finally:
            os.close(fd)
    except OSError as exc:
        logger.warning("could not prepare MCP stderr log %s: %s", log_path, exc)
    return run_id


def _spec_to_connection(spec: MCPServerSpec) -> dict:
    if not spec.sanitize_stdout:
        connection: dict = {
            "transport": "stdio",
            "command": spec.command,
            "args": list(spec.args),
        }
        if spec.env:
            connection["env"] = dict(spec.env)
        if spec.cwd:
            connection["cwd"] = spec.cwd
        return connection

    # Some MCP servers (notably mrkrsl/web-search-mcp) are careless about
    # what they write to stdout: startup banners, shutdown notices, etc.
    # The stdio transport then tries to JSON-parse those lines and, on
    # shutdown, the resulting ValidationError races against stream close
    # and surfaces as an ExceptionGroup[BrokenResourceError] inside the
    # tool call. Fix it at the subprocess level:
    #   1. stderr goes to a per-server log file (so we can still debug).
    #   2. stdout passes through grep that only forwards lines starting
    #      with '{' — JSON-RPC messages are always JSON objects, so this
    #      is a safe filter that drops every free-form stdout print.
    inner = shlex.join([spec.command, *spec.args])
    log_path = os.path.join(_mcp_log_dir(), f"{spec.name}.stderr.log")
    prepare_stderr_log(log_path)
    pipeline = (
        f"{inner} 2>>{shlex.quote(log_path)} "
        f"| grep --line-buffered '^{{'"
    )
    conn: dict = {
        "transport": "stdio",
        "command": "/bin/sh",
        "args": ["-c", pipeline],
    }
    if spec.env:
        conn["env"] = dict(spec.env)
    return conn


def _proc_stat(path) -> tuple[str, int, int, str] | None:
    """Return (state, ppid, pgrp, starttime) from a /proc stat file, or None.

    The comm field may contain spaces and ") ", so fields start after the
    last ")"; any unreadable or malformed record is skipped.
    """
    try:
        text = Path(path).read_text()
        fields = text[text.rindex(")") + 1:].split()
        return fields[0], int(fields[1]), int(fields[2]), fields[19]
    except (OSError, ValueError, IndexError):
        return None


async def _bounded_web_search(connection: dict, operation, timeout_ms: int):
    """Bound one web-search session, retaining a received result across cleanup."""
    if not 1 <= timeout_ms <= 300000:
        raise ValueError("Invalid DEFAULT_TIMEOUT: integer milliseconds 1–300000 required")
    timeout_message = (
        "Web Search timed out before a result was received "
        f"(startup, initialization, call and cleanup included; DEFAULT_TIMEOUT={timeout_ms} ms)"
    )
    loop = asyncio.get_running_loop()
    total = timeout_ms / 1000
    reserve = min(15, max(1.5, total * 0.05), total / 2)
    deadline = loop.time() + total
    work_deadline = deadline - reserve
    kill_deadline = deadline - min(0.5, reserve / 2)
    call_id = uuid.uuid4().hex
    connection = {
        **connection,
        "env": {**connection.get("env", {}), "_AGENT_WEB_SEARCH_CALL_ID": call_id},
    }
    owned: dict[int, tuple[str, int]] = {}
    result: list = []
    stop = asyncio.Event()

    def remember_processes() -> None:
        # Read metadata globally, but inspect env only on this Python process's children.
        records = {}
        for path in Path("/proc").glob("[0-9]*/stat"):
            record = _proc_stat(path) if path.parent.name.isdigit() else None
            if record is not None:
                records[int(path.parent.name)] = record
        roots = set()
        marker = f"_AGENT_WEB_SEARCH_CALL_ID={call_id}".encode()
        for pid, (_state, ppid, _group, _started) in records.items():
            if ppid != os.getpid():
                continue
            try:
                if marker in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"):
                    roots.add(pid)
            except OSError:
                continue
        family = roots | {
            pid for pid, (started, _group) in owned.items()
            if pid in records and records[pid][3] == started
        }
        while True:
            expanded = family | {pid for pid, record in records.items() if record[1] in family}
            if expanded == family:
                break
            family = expanded
        for pid in family:
            if pid in records and pid not in owned:
                owned[pid] = (records[pid][3], records[pid][2])

    observer_failed = False

    def observe_once() -> None:
        # An observer fault is logged once; it never replaces a result or the original error.
        nonlocal observer_failed
        try:
            remember_processes()
        except Exception:
            if not observer_failed:
                observer_failed = True
                logger.warning("Web Search process observation failed; continuing", exc_info=True)

    def kill_owned() -> None:
        observe_once()
        for pid, (started, group) in sorted(owned.items(), reverse=True):
            try:
                record = _proc_stat(f"/proc/{pid}/stat")
                if record is None or record[3] != started or record[0] == "Z":
                    continue
                if group == pid and record[2] == pid:
                    os.killpg(pid, signal.SIGKILL)
                else:
                    os.kill(pid, signal.SIGKILL)
            except Exception:
                continue

    async def observe() -> None:
        while not stop.is_set():
            observe_once()
            try:
                await asyncio.wait_for(stop.wait(), 0.02)
            except TimeoutError:
                pass

    def publish(value) -> None:
        result[:] = [value]

    task = asyncio.create_task(operation(connection, publish, work_deadline))
    watcher = asyncio.create_task(observe())

    async def settle() -> None:
        if not task.done():
            await asyncio.wait({task}, timeout=max(0, kill_deadline - loop.time()))
        if not task.done():
            kill_owned()
            task.cancel()
            await asyncio.wait({task}, timeout=max(0, deadline - loop.time()))
        if not task.done():
            # Consume its eventual exception without extending the caller's budget.
            task.add_done_callback(lambda done: done.exception() if not done.cancelled() else None)

    def settled_error() -> BaseException | None:
        # Retrieving the outcome also keeps asyncio from reporting it as never retrieved.
        if task.done() and not task.cancelled():
            return task.exception()
        return None

    timed_out = False
    try:
        await asyncio.wait({task}, timeout=max(0, work_deadline - loop.time()))
        if not task.done() and not result:
            timed_out = True
            task.cancel()
        await settle()
        error = settled_error()
        if result:
            if task.cancelled() or not task.done() or error is not None:
                logger.warning("Web Search cleanup failed after a result was received; retaining result")
            return result[0]
        if timed_out:
            # Whatever the cancelled session raised later (a late response can surface as a
            # TaskGroup error), the fact is that no result arrived within the budget.
            if error is not None:
                logger.debug("Web Search task ended after its timeout cancellation", exc_info=error)
            raise TimeoutError(timeout_message) from error
        if error is not None:
            raise error
        raise TimeoutError(timeout_message)
    except asyncio.CancelledError:
        logger.info(
            "Web Search caller cancelled; result_received=%s", bool(result),
        )
        task.cancel()
        await settle()
        error = settled_error()
        if error is not None:
            logger.debug("Web Search task ended after caller cancellation", exc_info=error)
        raise
    finally:
        stop.set()
        try:
            await watcher
        except Exception:
            logger.warning("Web Search process observer ended with an error", exc_info=True)


async def _load_web_search_tools(connection: dict, timeout_ms: int) -> list:
    from langchain_mcp_adapters.client import MultiServerMCPClient
    from langchain_mcp_adapters.sessions import create_session

    async def intercept(request, _handler):
        # The installed adapter does not expose call_tool(meta=...) or a result
        # before __aexit__. Keep its interceptor and native session API locally.
        async def execute(call_connection, publish, work_deadline):
            captured_error = None
            async with create_session(call_connection) as session:
                try:
                    await session.initialize()
                    remaining = max(
                        0,
                        (work_deadline - asyncio.get_running_loop().time()) * 1000
                        - min(250, timeout_ms * 0.025),
                    )
                    response = await session.call_tool(
                        request.name, request.args,
                        meta={"web_search_work_ms": remaining},
                    )
                    publish(response)
                except Exception as exc:
                    captured_error = exc
            # Match the adapter's existing behavior: do not let the session's
            # TaskGroup wrap a useful protocol error during context exit.
            if captured_error is not None:
                raise captured_error
        return await _bounded_web_search(connection, execute, timeout_ms)

    async def discover(call_connection, publish, _work_deadline):
        client = MultiServerMCPClient(
            connections={"web_search": call_connection},
            tool_interceptors=[intercept],
        )
        publish(await client.get_tools())

    # Only discovery uses the startup cap; intercept() above keeps timeout_ms for calls.
    startup_ms = min(WEB_SEARCH_STARTUP_TIMEOUT_MS, timeout_ms)
    try:
        return await _bounded_web_search(connection, discover, startup_ms)
    except TimeoutError as exc:
        raise TimeoutError(
            f"Web Search startup timeout ({startup_ms} ms) before a result was received "
            "(startup, initialization, tool listing and cleanup included; limit is "
            f"min({WEB_SEARCH_STARTUP_TIMEOUT_MS} ms, DEFAULT_TIMEOUT={timeout_ms} ms))"
        ) from exc


async def load_mcp_tools_with_families(
    specs: list[MCPServerSpec] | None = None,
    *,
    diagnostics: list[str] | None = None,
    reserved_tool_names: set[str] | None = None,
) -> tuple[list, dict[str, str]]:
    """Load MCP tools and return a tool-name to server-family map."""
    if specs is None:
        specs = resolve_mcp_specs(diagnostics=diagnostics)
    if not specs:
        return [], {}

    # Some upstream MCP servers (e.g. mrkrsl/web-search-mcp) print banners
    # on stdout instead of stderr. The stdio client logs each non-JSON line
    # as an exception; silence that channel so user-facing output stays clean.
    logging.getLogger("mcp.client.stdio").setLevel(logging.CRITICAL)

    from langchain_mcp_adapters.client import MultiServerMCPClient

    tools: list = []
    families: dict[str, str] = {}
    if reserved_tool_names is None:
        from agent.tools.inventory import base_tool_names

        claimed_names = {*base_tool_names(), "citation_workflow"}
    else:
        claimed_names = set(reserved_tool_names)
    async def discover(spec: MCPServerSpec) -> tuple[list | None, str, Exception | None]:
        stage = "prepare"
        try:
            connections = {spec.name: _spec_to_connection(spec)}
            stage = "load"
            if spec.name == "web_search":
                server_tools = await _load_web_search_tools(
                    connections[spec.name], int(spec.env.get("DEFAULT_TIMEOUT", "300000")),
                )
            else:
                client = MultiServerMCPClient(connections=connections)
                try:
                    async with asyncio.timeout(MCP_DISCOVERY_TIMEOUT_SECONDS) as limit:
                        server_tools = await client.get_tools()
                except TimeoutError as exc:
                    if not limit.expired():
                        raise
                    raise TimeoutError(
                        f"no tool list within {MCP_DISCOVERY_TIMEOUT_SECONDS:g} s"
                    ) from exc
        except Exception as exc:
            return None, stage, exc
        return server_tools, stage, None

    # Servers start independently, so discover them concurrently; results
    # are then processed in spec order so diagnostics and collisions are
    # reported exactly as a sequential load would report them.
    discovered = await asyncio.gather(*(discover(spec) for spec in specs))
    loaded: list[tuple[MCPServerSpec, list, tuple[str, ...]]] = []
    for spec, (server_tools, stage, exc) in zip(specs, discovered):
        if exc is not None:
            detail = _describe_failure(exc)
            if spec.sanitize_stdout:
                log_path = os.path.join(_mcp_log_dir(create=False), f"{spec.name}.stderr.log")
                detail += f"; stderr log: {log_path}"
            logger.warning("MCP server %r failed during %s: %s", spec.name, stage, detail)
            if diagnostics is not None:
                diagnostics.append(
                    f"mcp:{spec.name}: applied_but_unavailable: {stage}: {detail}"
                )
            continue
        server_names = tuple(
            getattr(tool, "name", None)
            for tool in server_tools
        )
        if any(not name for name in server_names):
            logger.warning("MCP server %r returned an unnamed tool", spec.name)
            if diagnostics is not None:
                diagnostics.append(f"mcp:{spec.name}: unnamed tool")
            continue
        duplicates = {
            name for name in server_names if server_names.count(name) > 1
        }
        conflicts = claimed_names.intersection(server_names)
        if duplicates or conflicts:
            detail = sorted(duplicates | conflicts)
            logger.warning(
                "MCP server %r has tool-name collisions: %s",
                spec.name,
                ", ".join(detail),
            )
            if diagnostics is not None:
                diagnostics.append(
                    f"mcp:{spec.name}: tool-name collision: "
                    + ", ".join(detail)
                )
            continue
        loaded.append((spec, list(server_tools), server_names))

    # Preserve legacy servers in their configured order. Drop-ins are then
    # admitted as a group so two colliding drop-ins are both excluded instead
    # of whichever happened to load second silently losing.
    accepted: list[tuple[MCPServerSpec, list, tuple[str, ...]]] = []
    legacy_names = set(claimed_names)
    legacy_server_ids: set[str] = set()
    legacy_families: set[str] = set()
    dropins: list[tuple[MCPServerSpec, list, tuple[str, ...]]] = []
    for loaded_server in loaded:
        spec, _server_tools, server_names = loaded_server
        if spec.dropin:
            dropins.append(loaded_server)
            continue
        conflicts = legacy_names.intersection(server_names)
        if conflicts:
            detail = ", ".join(sorted(conflicts))
            logger.warning(
                "MCP server %r has tool-name collisions: %s",
                spec.name,
                detail,
            )
            if diagnostics is not None:
                diagnostics.append(
                    f"mcp:{spec.name}: tool-name collision: {detail}"
                )
            continue
        accepted.append(loaded_server)
        legacy_names.update(server_names)
        legacy_server_ids.add(spec.name.casefold())
        legacy_families.add((spec.family or spec.name).casefold())

    name_owners: dict[str, list[int]] = defaultdict(list)
    server_owners: dict[str, list[int]] = defaultdict(list)
    family_owners: dict[str, list[int]] = defaultdict(list)
    rejected: dict[int, set[str]] = defaultdict(set)
    for index, (spec, _server_tools, server_names) in enumerate(dropins):
        server_id = spec.name.casefold()
        family = (spec.family or spec.name).casefold()
        if server_id in legacy_server_ids:
            rejected[index].add(f"server ID {spec.name}")
        if family in legacy_families:
            rejected[index].add(f"family {spec.family or spec.name}")
        for name in set(server_names):
            if name in legacy_names:
                rejected[index].add(f"tool {name}")
            name_owners[name].append(index)
        server_owners[server_id].append(index)
        family_owners[family].append(index)

    for label, owners_by_value in (
        ("tool", name_owners),
        ("server ID", server_owners),
        ("family", family_owners),
    ):
        for value, owners in owners_by_value.items():
            if len(owners) > 1:
                for index in owners:
                    rejected[index].add(f"{label} {value}")

    for index, loaded_server in enumerate(dropins):
        spec, _server_tools, _server_names = loaded_server
        if index in rejected:
            detail = ", ".join(sorted(rejected[index]))
            logger.warning(
                "Drop-in MCP server %r has collisions: %s",
                spec.name,
                detail,
            )
            if diagnostics is not None:
                diagnostics.append(f"mcp:{spec.name}: collision: {detail}")
            continue
        accepted.append(loaded_server)

    for spec, server_tools, server_names in accepted:
        tools.extend(server_tools)
        family = spec.family or spec.name
        for tool_name in server_names:
            families[tool_name] = family
    return tools, families
