"""The desktop /index command: bring the opened project's search index up to date."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

from agent.cli.slash_commands import ParsedSlashCommand, SlashCommandResult
from agent.config import AgentConfig
from agent.desktop.errors import DesktopServiceError
from agent.project_index import (
    apply_project_index,
    describe_plan,
    plan_details,
    plan_project_index,
    project_index_directory,
    render_result,
    up_to_date,
)


class _IndexCommandOps:
    """DesktopService's part of /index; `self` is the DesktopService."""

    def _project_config(self, config: AgentConfig) -> AgentConfig:
        """The given settings with the opened project's own index."""
        return replace(config, persist_dir=project_index_directory(self._require_project()["historyDirectory"]))

    async def _execute_desktop_index_command(self, parsed: ParsedSlashCommand) -> SlashCommandResult:
        if parsed.args:
            raise DesktopServiceError(
                "PROTOCOL_INVALID", "/index takes no arguments; it always covers the opened project.",
            )
        project = self._require_project()
        config = self._project_config(self.config)
        root = Path(project["rootPath"])
        try:
            plan = await plan_project_index(
                root, config, private=(project["historyDirectory"], self.config.state_dir),
            )
            if plan.empty:
                return SlashCommandResult(message=up_to_date(plan))
            await self._require_operation_approval(
                "knowledge.index", str(root), f"Update this project's search index: {describe_plan(plan)}.",
                parameters=plan_details(plan, config),
            )
            result = await apply_project_index(plan, config, progress=self._index_progress())
        except DesktopServiceError:
            raise
        except Exception as exc:
            raise self._map_exception("knowledge.index", exc) from exc
        return SlashCommandResult(message=render_result(plan, result))

    def _index_progress(self):
        turn = self._running_turn
        if turn is None or turn.event_sink is None:
            return None
        sink, loop, last = turn.event_sink, asyncio.get_running_loop(), -1

        def progress(done: int, total: int) -> None:
            # Called from the worker thread, once per folder; report each tenth.
            nonlocal last
            if done * 10 // total != last:
                last = done * 10 // total
                loop.call_soon_threadsafe(sink, "stage.changed", {"stage": f"index {done}/{total}"})

        return progress
