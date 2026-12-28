"""The prompt says what this session can do, and what an earlier turn was run with."""

import asyncio
from pathlib import Path

from conftest import make_astream_graph
from writing_support import _desk

from agent.config import AgentConfig
from agent.desktop.project_ops import _ProjectOps
from agent.session import MAX_SKILL_SUMMARY, ChatSession
from agent.skills import SkillMetadata


def _session(monkeypatch, tmp_path, skills):
    monkeypatch.setattr("agent.session.build_graph", lambda *_args, **_kwargs: make_astream_graph(answer="ok"))
    return ChatSession(AgentConfig(persist_dir=str(tmp_path)), loaded_skills=skills)


def test_loaded_skills_are_listed_and_bounded(monkeypatch, tmp_path):
    skills = [SkillMetadata("grill", "Checks an argument.", Path("x")), SkillMetadata("long", "y" * 5_000, Path("x"))]
    prompt = [str(message.content) for message in _session(monkeypatch, tmp_path, skills).base_prompt_history()]
    block = next(part for part in prompt if part.startswith("[Skills loaded in this session]"))
    assert "- grill: Checks an argument." in block and len(block) < MAX_SKILL_SUMMARY + 500
    assert not any(part.startswith("[Skills loaded") for part in (
        str(message.content) for message in _session(monkeypatch, tmp_path, []).base_prompt_history()))


def test_an_earlier_turn_names_what_it_ran_with(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        await desk.send("請整理我說過的要求", action={"kind": "propose"})
        await desk.send("你剛才用了什麼？")
        assert desk.history()[0].endswith("[The author ran this turn with: button Propose requirements]")
        assert "The author ran this turn" not in desk.turns()[0].semantic_input
        await desk.send("謝謝")
        assert "The author ran this turn" not in desk.history()[1]

    asyncio.run(run())


def test_the_app_note_names_the_real_buttons():
    source = "".join(path.read_text(encoding="utf-8") for path in (
        Path("desktop/src/components/Composer.tsx"), Path("desktop/src/components/WritingPanel.tsx")))
    for label in ("Propose requirements", "Try a passage", "Draft new document", "Analyze document"):
        assert label in source and label in _ProjectOps._APP_NOTE
