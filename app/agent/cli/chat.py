"""CLI entry point for the agent package."""

import argparse
import asyncio
import logging
import unicodedata
import uuid
from pathlib import Path

from langgraph.errors import GraphRecursionError

from agent.cli.prompting import LineReader, build_line_reader
from agent.cli.runtime import CondaRuntimeError, require_conda_runtime
from agent.cli.slash_commands import (
    ParsedSlashCommand,
    SlashCommand,
    SlashCommandContext,
    SlashCommandError,
    SlashCommandResult,
    build_default_registry,
    execute_slash_command,
    parse_slash_command,
)
from agent.config import AgentConfig, validate_graph_recursion_limit
from agent.diagnostics import (
    attach_incident,
    incident_reference,
    install_diagnostic_log,
)
from agent.project_index import cli_index_directory
from agent.session import ChatSession
from agent.turns.safety import build_recovery_message

logger = logging.getLogger(__name__)

_EXIT_COMMANDS = {"q", "quit", "exit"}
_CITATION_STOP_ARGUMENTS = {"off", "none", "deactivate"}


def _parse_graph_steps(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "graph recursion limit must be an integer"
        ) from exc
    try:
        return validate_graph_recursion_limit(parsed)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _normalize_cli_command(value: str) -> str:
    """Normalize short CLI commands without mutating messages sent to the agent."""
    normalized = unicodedata.normalize("NFKC", value.strip())
    visible_chars = [
        char
        for char in normalized
        if unicodedata.category(char) not in {"Cc", "Cf"}
    ]
    return "".join(visible_chars).strip().casefold()


def _is_blank_input(value: str) -> bool:
    return not _normalize_cli_command(value)


def _is_exit_input(value: str) -> bool:
    return _normalize_cli_command(value) in _EXIT_COMMANDS


def _print_progress(node_name: str, new_msgs: list) -> None:
    """Stream tool-call activity to the user without dumping payloads."""
    from langchain_core.messages import AIMessage, ToolMessage

    for msg in new_msgs:
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            for call in msg.tool_calls:
                name = call.get("name", "?")
                print(f"  → calling {name}", flush=True)
        elif isinstance(msg, ToolMessage):
            name = getattr(msg, "name", "?")
            content = getattr(msg, "content", "") or ""
            errored = (
                getattr(msg, "status", None) == "error"
                or (isinstance(content, str) and content.startswith("Tool error:"))
            )
            symbol = "✗" if errored else "✓"
            suffix = " errored" if errored else " returned"
            print(f"  {symbol} {name}{suffix}", flush=True)


def _print_banner(session=None) -> None:
    mcp_families = sorted(set(getattr(session, "mcp_families", {}).values()))
    mcp_status = ", ".join(mcp_families) or "none"
    print(
        "Agent Chat (LangGraph mode). Type 'q' to quit.\n"
        f"MCP: {mcp_status}\n"
    )


def _print_cli_message(message: str) -> None:
    print(f"\n{message}\n")


def _command_feeds_agent(
    command: SlashCommand,
    parsed: ParsedSlashCommand,
) -> bool:
    if command.skill_name is not None:
        return True
    return (
        command.name.casefold() == "citation"
        and bool(parsed.args)
        and not (len(parsed.args) == 1 and parsed.args[0].casefold() in _CITATION_STOP_ARGUMENTS)
    )


def _display_only_result_text(value: object) -> str:
    if not isinstance(value, SlashCommandResult) or value.followup_input is not None:
        raise SlashCommandError(
            "local command returned an unsupported result"
        )
    if value.message.strip():
        return value.message
    if value.clear_screen:
        return "Screen cleared."
    if value.should_exit:
        return "Session closed."
    raise SlashCommandError("local command returned no displayable result")


def _clear_terminal() -> None:
    # \033[H = home, \033[2J = clear viewport, \033[3J = clear scrollback.
    # Without 3J modern terminals keep prior lines reachable by scrolling up,
    # so /clear only appears to clear.
    print("\033[H\033[2J\033[3J", end="", flush=True)


async def _run(
    args: argparse.Namespace,
    read_line: LineReader | None = None,
) -> None:
    config = AgentConfig(
        graph_recursion_limit=args.max_graph_steps
        if args.max_graph_steps is not None
        else AgentConfig.graph_recursion_limit,
        project_dir=args.project,
    )
    config.persist_dir = cli_index_directory(config.state_dir, Path(args.project or "."))
    session = await ChatSession.create(
        config,
        load_mcp=not args.no_mcp,
        progress_cb=_print_progress,
    )
    command_registry = build_default_registry(session)
    reader = read_line or build_line_reader(command_registry=command_registry)

    _print_banner(session)

    while True:
        try:
            raw_input = await reader(">> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if _is_blank_input(raw_input):
            continue
        if _is_exit_input(raw_input):
            break

        display_input = raw_input.strip()
        user_input = display_input
        skill_name = None
        try:
            parsed = parse_slash_command(user_input)
        except SlashCommandError as exc:
            _print_cli_message(f"(cli error: {exc})")
            continue

        if parsed is not None:
            command = command_registry.get(parsed.name)
            if command is None:
                _print_cli_message(
                    f"(cli error: unknown slash command: /{parsed.name})"
                )
                continue
            if not _command_feeds_agent(command, parsed):
                try:
                    result, outcome = await session.run_display_only_turn(
                        display_input,
                        lambda: execute_slash_command(
                            parsed,
                            SlashCommandContext(
                                session=session,
                                registry=command_registry,
                            ),
                        ),
                        _display_only_result_text,
                        turn_id=uuid.uuid4().hex,
                    )
                except SlashCommandError as exc:
                    _print_cli_message(f"(cli error: {exc})")
                    continue
                if isinstance(result, SlashCommandResult) and result.clear_screen:
                    _clear_terminal()
                    _print_banner(session)
                _print_cli_message(outcome.text)
                if isinstance(result, SlashCommandResult) and result.should_exit:
                    break
                continue
            try:
                result = await execute_slash_command(
                    parsed,
                    SlashCommandContext(
                        session=session,
                        registry=command_registry,
                    ),
                )
            except SlashCommandError as exc:
                _print_cli_message(f"(cli error: {exc})")
                continue

            if result.clear_screen:
                _clear_terminal()
                _print_banner(session)
            if result.message:
                _print_cli_message(result.message)
            if result.should_exit:
                break
            if not result.followup_input:
                continue
            # e.g. /citation <text>: retain the original slash command for
            # display while only the follow-up prompt enters model context.
            user_input = result.followup_input
            skill_name = result.skill_name

        try:
            response = await session.turn(
                user_input,
                display_input=display_input,
                turn_id=uuid.uuid4().hex,
                skill_name=skill_name,
            )
        except GraphRecursionError:
            response = (
                f"(agent hit graph recursion limit of "
                f"{config.graph_recursion_limit} supersteps without settling. "
                "Try rephrasing or narrowing the question.)"
            )
        except Exception as exc:
            incident, is_new = attach_incident(exc)
            if is_new:
                logger.error(
                    "CLI turn failed (incident %s): %s",
                    incident,
                    type(exc).__name__,
                    exc_info=exc,
                )
            response = (
                f"(agent error: {type(exc).__name__}: {exc}) "
                + incident_reference(incident)
            )
        if not str(response).strip():
            response = build_recovery_message(
                user_input=user_input,
                had_tool_results=False,
            )
        print(f"\n{response}\n")


def main():
    parser = argparse.ArgumentParser(
        description="Chat with the research agent in the terminal."
    )
    parser.add_argument(
        "--max-graph-steps", type=_parse_graph_steps, default=None,
        help=(
            "Max LangGraph supersteps per graph invocation "
            f"(default: {AgentConfig.graph_recursion_limit})"
        ),
    )
    parser.add_argument(
        "--project", default=None,
        help="Folder that /index makes searchable (default: the current directory)",
    )
    parser.add_argument(
        "--no-mcp", action="store_true",
        help="Disable all MCP tool loading for this run.",
    )
    args = parser.parse_args()
    try:
        require_conda_runtime("app")
    except CondaRuntimeError as exc:
        parser.error(str(exc))
    install_diagnostic_log("cli", echo_stderr=True)
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
