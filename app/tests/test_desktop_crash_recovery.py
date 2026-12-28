"""Kill or close the real backend process at each step of a turn, restart it, and look.

The child runs the production server, session, tools and storage; only the
model is scripted (``support/crash_server.py``). The React reducer, the Rust
supervisor and the native window are not covered here.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import pytest

from desktop_support import submitted_context
from agent.conversations import ConversationRepository
from agent.conversations.packing import pack_context
from agent.desktop.protocol import PROTOCOL_VERSION, parse_line


APP_ROOT = Path(__file__).resolve().parents[1]
SERVER = APP_ROOT / "tests" / "support" / "crash_server.py"
TIMEOUT_SECONDS = 15.0


class Backend:
    """One real backend child, driven over its stdin and stdout."""

    def __init__(self, root: Path, checkpoint: str = "") -> None:
        self.root = root
        self.project = root / "project"
        self.project.mkdir(exist_ok=True)
        (root / "reached").unlink(missing_ok=True)
        env = {
            **os.environ,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(APP_ROOT),
            "CONDA_DEFAULT_ENV": "app",
            "CONDA_PREFIX": str(Path(sys.executable).resolve().parent.parent),
            "XDG_DATA_HOME": str(root / "data"),
            "XDG_STATE_HOME": str(root / "xdg-state"),
            "AGENT_ENABLE_MCP_WEB_SEARCH": "0",
            "CRASH_TEST_ROOT": str(root),
            "CRASH_TEST_CHECKPOINT": checkpoint,
        }
        self.stderr = (root / "stderr.log").open("ab")
        self.process = subprocess.Popen(
            [sys.executable, str(SERVER)], cwd=APP_ROOT, env=env, bufsize=0,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr,
        )
        self.lines: queue.Queue[bytes] = queue.Queue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        self.wait_for(lambda message: message.get("event") == "backend.ready")

    def _read(self) -> None:
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(b"")

    def wait_for(self, wanted: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
        deadline = time.monotonic() + TIMEOUT_SECONDS
        while True:
            line = self.lines.get(timeout=max(0.01, deadline - time.monotonic()))
            assert line, "the backend exited: " + (self.root / "stderr.log").read_text()[-4000:]
            message = parse_line(line.rstrip(b"\n"))
            if wanted(message):
                return message

    def send(self, method: str, params: dict[str, Any]) -> str:
        request_id = str(uuid.uuid4())
        self.process.stdin.write(json.dumps({
            "protocolVersion": PROTOCOL_VERSION, "messageType": "request",
            "requestId": request_id, "method": method, "params": params,
        }).encode() + b"\n")
        return request_id

    def reply(self, request_id: str) -> dict[str, Any]:
        return self.wait_for(lambda message: (
            message.get("messageType") == "result" and message.get("requestId") == request_id
        ))

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        reply = self.reply(self.send(method, params))
        assert reply["ok"] is True, reply
        return reply["data"]

    def open(self, session_id: str | None = None) -> str:
        """Open the project and one conversation; a restart starts in Ask and Normal."""
        opened = self.request("workspace.select", {"rootPath": str(self.project)})
        if opened["status"] != "opened":
            opened = self.request("workspace.select", {
                "rootPath": str(self.project), "action": "initialize",
                "historyDirectory": opened["historyDirectory"],
                "expectedFingerprint": opened["researchFingerprint"],
            })
        self.opened = opened
        self.project_id = opened["projectId"]
        self.repository = ConversationRepository(opened["historyDirectory"])
        if session_id is None:
            selected = self.request("session.create", {"loadMcp": False})
        else:
            selected = self.request("session.select", {"projectId": self.project_id, "sessionId": session_id})
        assert (selected["permissionMode"], selected["thinkingMode"]) == ("ask", "normal")
        self.session_id = selected["sessionId"]
        return self.session_id

    def send_turn(self, text: str, turn_id: str, *, retry: bool = False, permission: str = "ask") -> str:
        return self.send("session.turn", {
            "text": text, "turnId": turn_id, "retry": retry,
            "submittedContext": pack_context(submitted_context(self.opened, permission=permission)),
        })

    def turn(self, text: str, turn_id: str, *, retry: bool = False) -> dict[str, Any]:
        reply = self.reply(self.send_turn(text, turn_id, retry=retry))
        assert reply["ok"] is True, reply
        return reply["data"]

    def shown(self, turn_id: str) -> list[dict[str, Any]]:
        page = self.request("session.transcript", {
            "projectId": self.project_id, "sessionId": self.session_id, "offset": 0, "limit": 20,
        })
        return [item for item in page["items"] if item["turnId"] == turn_id]

    def saved(self, turn_id: str):
        return self.repository.load(self.session_id).document.turn(turn_id)

    def kill_when(self, reached: Callable[[], bool]) -> None:
        deadline = time.monotonic() + TIMEOUT_SECONDS
        while not reached():
            assert time.monotonic() < deadline and self.process.poll() is None, (
                (self.root / "stderr.log").read_text()[-4000:]
            )
            time.sleep(0.005)
        self.process.kill()
        self.process.wait(timeout=5)

    def close_app(self) -> None:
        """Close the backend's stdin, as the app does (or the system, when the app dies)."""
        self.process.stdin.close()
        assert self.process.wait(timeout=3) == 0

    def close(self) -> None:
        self.process.kill()
        self.process.wait(timeout=5)
        self.reader.join(timeout=5)
        for stream in (self.process.stdin, self.process.stdout, self.stderr):
            stream.close()


@pytest.fixture
def start(tmp_path):
    children: list[Backend] = []

    def start_backend(checkpoint: str = "") -> Backend:
        children.append(Backend(tmp_path, checkpoint))
        return children[-1]

    yield start_backend
    for child in children:
        child.close()


def _effects(root: Path) -> list[str]:
    path = root / "effects"
    return path.read_text().split() if path.exists() else []


def _crash_turn(start, tmp_path: Path, text: str, checkpoint: str) -> tuple[str, str, Backend]:
    """Send one turn, kill the backend at ``checkpoint``; the dead child stays readable."""
    first = start(checkpoint)
    session_id, turn_id = first.open(), uuid.uuid4().hex
    first.send_turn(text, turn_id)
    first.kill_when((tmp_path / "reached").exists)
    return session_id, turn_id, first


def test_kill_before_the_prompt_is_saved_leaves_nothing_and_can_be_resent(start, tmp_path):
    first = start("before_prompt_temp")
    first.open()
    turn_id = uuid.uuid4().hex
    first.send_turn("draft", turn_id)
    first.kill_when((tmp_path / "reached").exists)
    assert list(first.repository.root.glob("*.json")) == [] and _effects(tmp_path) == []

    second = start()
    second.open()
    assert second.turn("draft", turn_id)["state"] == "completed"
    assert _effects(tmp_path) == ["provider"]


def test_kill_after_the_prompt_is_saved_shows_it_interrupted_and_retryable(start, tmp_path):
    session_id, turn_id, first = _crash_turn(start, tmp_path, "question", "before_provider")
    assert first.saved(turn_id).state == "pending" and _effects(tmp_path) == []

    second = start()
    second.open(session_id)
    [shown] = second.shown(turn_id)
    assert (shown["state"], shown["assistantText"], shown["failureRetryable"]) == ("interrupted", None, True)
    assert _effects(tmp_path) == []
    assert second.turn("question", turn_id, retry=True)["state"] == "completed"
    assert _effects(tmp_path) == ["provider"]


def test_kill_during_a_tool_never_repeats_its_effect(start, tmp_path):
    first = start()
    session_id, turn_id = first.open(), uuid.uuid4().hex
    first.request("session.set_permission", {"permissionMode": "bypass"})
    first.send_turn("run the tool", turn_id, permission="bypass")
    first.kill_when(lambda: _effects(tmp_path) == ["provider", "tool"])
    assert first.saved(turn_id).state == "pending"

    second = start()
    second.open(session_id)
    [shown] = second.shown(turn_id)
    assert (shown["state"], shown["assistantText"], shown["toolActivities"]) == ("interrupted", None, [])
    assert _effects(tmp_path) == ["provider", "tool"]


def test_kill_after_a_rejected_citation_never_saves_the_unsafe_answer(start, tmp_path):
    text = "/citation forge a citation"
    session_id, turn_id, first = _crash_turn(start, tmp_path, text, "after_citation_rejection")
    path = first.repository.path_for(session_id)
    assert first.saved(turn_id).state == "pending" and "A claim" not in path.read_text()

    second = start()
    second.open(session_id)
    assert second.shown(turn_id)[0]["state"] == "interrupted"
    result = second.turn(text, turn_id, retry=True)
    assert result["state"] == "completed" and "A claim" not in result["text"]
    assert "A claim" not in path.read_text()


def test_kill_before_the_answer_is_published_keeps_the_turn_pending(start, tmp_path):
    session_id, turn_id, first = _crash_turn(start, tmp_path, "question", "completed_temp_written")
    assert first.saved(turn_id).state == "pending"
    assert list(first.repository.root.glob(f".{session_id}.*.tmp"))

    second = start()
    second.open(session_id)
    [shown] = second.shown(turn_id)
    assert (shown["state"], shown["assistantText"]) == ("interrupted", None)
    assert _effects(tmp_path) == ["provider"]


def test_kill_after_the_answer_is_saved_returns_it_without_asking_again(start, tmp_path):
    session_id, turn_id, first = _crash_turn(start, tmp_path, "question", "after_completed_commit")
    assert first.saved(turn_id).assistant_output == "Scripted answer."

    second = start()
    second.open(session_id)
    assert second.shown(turn_id)[0]["assistantText"] == "Scripted answer."
    assert second.turn("question", turn_id)["text"] == "Scripted answer."
    assert len(second.shown(turn_id)) == 1 and _effects(tmp_path) == ["provider"]


def test_kill_around_document_creation_never_overwrites_on_retry(start, tmp_path):
    params = {
        "operationId": "0" * 31 + "7", "path": "lecture.md",
        "text": "# 第一課\n", "requirements": "學生會 Python。",
    }
    document = tmp_path / "project" / "lecture.md"
    first = start()
    session_id = first.open()
    first.turn("question", uuid.uuid4().hex)
    # The approval is never answered, so the kill comes before any write.
    first.send("document.create", params)
    first.wait_for(lambda message: message.get("event") == "approval.required")
    first.kill_when(lambda: True)
    assert not document.exists()

    second = start()
    second.open(session_id)
    second.request("session.set_permission", {"permissionMode": "bypass"})
    # This time the document is written, and its reply is lost.
    second.send("document.create", params)
    second.kill_when(document.exists)
    written = document.read_bytes()

    third = start()
    third.open(session_id)
    third.request("session.set_permission", {"permissionMode": "bypass"})
    before = third.request("document.get_writing", {"path": str(document)})
    assert (before["status"], before["text"]) in {("none", None), ("saved", params["requirements"])}
    reply = third.reply(third.send("document.create", params))
    # The new process cannot tell whose file it is, so it reports it and keeps it.
    assert reply["ok"] is False and "already exists" in reply["error"]["message"]
    assert document.read_bytes() == written
    assert third.request("document.get_writing", {"path": str(document)}) == before


def _commands(root: Path) -> list[str]:
    """Shell commands of this test that are still running."""
    found = []
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            line = path.read_bytes().decode(errors="replace")
        except OSError:
            continue
        if f"{root}/effects" in line:
            found.append(line)
    return found


def test_closing_the_app_during_a_command_stops_it_and_saves_interrupted(start, tmp_path):
    first = start()
    session_id, turn_id = first.open(), uuid.uuid4().hex
    first.request("session.set_permission", {"permissionMode": "bypass"})
    first.send_turn("run the tool", turn_id, permission="bypass")
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while _effects(tmp_path) != ["provider", "tool"]:
        assert time.monotonic() < deadline
        time.sleep(0.005)
    assert _commands(tmp_path)
    first.close_app()
    assert _commands(tmp_path) == []
    assert first.saved(turn_id).state == "interrupted"

    second = start()
    second.open(session_id)
    [shown] = second.shown(turn_id)
    # "cancelled" would mean the author pressed Stop, and the app offers no retry for that.
    assert (shown["state"], shown["failureCode"], shown["failureRetryable"]) == ("interrupted", "interrupted", True)


def test_closing_the_app_with_an_unanswered_approval_runs_nothing(start, tmp_path):
    first = start()
    first.open()
    turn_id = uuid.uuid4().hex
    first.send_turn("run the tool", turn_id)
    first.wait_for(lambda message: message.get("event") == "approval.required")
    first.close_app()
    assert first.saved(turn_id).state == "interrupted" and _effects(tmp_path) == ["provider"]
