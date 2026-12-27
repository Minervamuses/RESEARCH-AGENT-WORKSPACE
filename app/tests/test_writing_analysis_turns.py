"""Analyzing the open document: what the model gets, and which findings the app accepts."""

from __future__ import annotations

import asyncio
import json

import pytest
from langchain_core.messages import SystemMessage, ToolMessage

from agent.desktop.service import DesktopServiceError
from agent.document_context import (
    OMITTED_WRITING_HEADER, SNAPSHOT_HEADER, WRITING_COMPARISON_HEADER, WRITING_SPEC_HEADER, iter_document_blocks,
)
from writing_support import _desk

ANALYZE, TEXT = {"kind": "analyze"}, "Analyze this document's writing."
UNSAVED = "本研究尚未進行使用者實驗。"
THESIS = "\\section{研究設計}\r\n我們先描述資料收集。\r\n\\section{模型}\r\n學生先學 CNN，\r\n再學 PyTorch。\r\n\\section{限制}\r\n樣本只有一班。\r\n"
SPEC = "學生沒有 PyTorch 經驗。"


def _finding(text, evidence):
    return {"text": text, "evidence": evidence}


def _report(observations=(), inferred=(), **comparison):
    return [("report_document_analysis", {"observations": list(observations), "inferred": list(inferred), **comparison})]


async def _thesis(tmp_path, monkeypatch):
    desk = await _desk(tmp_path, monkeypatch, rules="# 規則\n")
    desk.a = desk.root / "thesis.tex"
    desk.a.write_bytes(THESIS.encode("utf-8"))
    return desk


async def _context(desk, **options):
    """A submission with one more sentence that exists only in the editor."""
    context = await desk.context(TEXT, desk.a, action=ANALYZE, **options)
    context["documentContext"]["sourceText"] += UNSAVED + "\r\n"
    context["documentContext"]["editorRevision"] += 1
    return context


def _statuses(desk):
    return [json.loads(m.content) for m in desk.model.calls[-1] if isinstance(m, ToolMessage)]


def _instructions(desk):
    return next(m.content for m in desk.model.calls[-1] if isinstance(m, SystemMessage) and "[Writing operation: analyze" in m.content)


def test_the_unsaved_text_is_analyzed_and_nothing_changes(tmp_path, monkeypatch):
    async def run():
        desk = await _thesis(tmp_path, monkeypatch)
        rules = (desk.root / "RESEARCH.md").read_bytes()
        desk.model.script = [_report(
            [_finding("說明實驗還沒做", "本研究尚未進行使用者實驗"), _finding("先講資料再講模型", "學生先學 CNN， 再學 PyTorch")],
            ["讀者可能是口試委員", "投稿期刊看不出來"],
        ), "整理如下。"]
        prompt = await desk.send(TEXT, context=await _context(desk))
        (snapshot,) = [block.value for block in iter_document_blocks(prompt, (SNAPSHOT_HEADER,))]
        assert snapshot["sourceText"].endswith(UNSAVED + "\r\n")
        assert desk.result["writingAnalysis"] == {
            "observations": [
                {"text": "說明實驗還沒做", "evidence": "本研究尚未進行使用者實驗", "line": 8},
                # The passage is shown as the document has it, line break included.
                {"text": "先講資料再講模型", "evidence": "學生先學 CNN，\r\n再學 PyTorch", "line": 4},
            ],
            "inferred": ["讀者可能是口試委員", "投稿期刊看不出來"],
            "contradictions": [], "worthChecking": [], "cannotTell": [],
        }
        assert set(desk.model.tools[-1]) == {"read_file", "bibliography_lookup", "report_document_analysis"}
        guidance = _instructions(desk)
        assert "Never present these as observed or settled" in guidance and "do not report results the text does not give" in guidance
        assert "No saved requirements are in use" in guidance and WRITING_COMPARISON_HEADER not in prompt
        assert desk.a.read_bytes() == THESIS.encode("utf-8") and (desk.root / "RESEARCH.md").read_bytes() == rules
        assert (await desk.get(desk.a))["status"] == "none"

    asyncio.run(run())


def test_saved_requirements_are_only_something_to_compare_with(tmp_path, monkeypatch):
    async def run():
        desk = await _thesis(tmp_path, monkeypatch)
        saved = await desk.save(desk.a, SPEC)
        await desk.send("他們寫過簡單的 CNN。", desk.b)
        before = desk.a.read_bytes()
        desk.model.script = [_report(
            [_finding("分成設計、模型、限制", "\\section{限制}")],
            contradictions=[_finding("規格要求僅列觀察，這段下了結論", "樣本只有一班")],
            worth_checking=[_finding("重教 CNN 的段落可能不需要", "學生先學 CNN")],
            cannot_tell=[_finding("看不出學生是否用過 PyTorch", "再學 PyTorch")],
        ), "整理如下。"]
        prompt = await desk.send(TEXT, context=await _context(desk))
        assert [block.value["text"] for block in iter_document_blocks(prompt, (WRITING_COMPARISON_HEADER,))] == [SPEC]
        assert WRITING_SPEC_HEADER not in prompt and "They are not observations about the text" in prompt
        analysis = desk.result["writingAnalysis"]
        assert [(name, analysis[name][0]["line"]) for name in ("contradictions", "worthChecking", "cannotTell")] == [
            ("contradictions", 7), ("worthChecking", 4), ("cannotTell", 5)]
        assert "is no reason to drop content" in _instructions(desk)
        assert await desk.get(desk.a) == saved and desk.a.read_bytes() == before
        # Comparison material is history in the next turn, where the saved ones are in force again.
        prompt = await desk.send("改短", desk.a)
        whole = "".join(str(m.content) for m in desk.model.calls[-1])
        assert WRITING_SPEC_HEADER in prompt and whole.count(SPEC) == 1
        assert WRITING_COMPARISON_HEADER not in whole and OMITTED_WRITING_HEADER in whole

    asyncio.run(run())


@pytest.mark.parametrize("report", [
    _report([_finding("學生沒有經驗", SPEC)]),  # Only in the requirements, not in the text.
    _report([_finding("有使用者實驗結果", "實驗結果顯示成績提升")]),
    _report([_finding("沒有依據", " \n")]),
    _report([_finding(" ", "樣本只有一班")]),
    _report([_finding("引用太長", THESIS + UNSAVED * 60)]),
    _report([_finding(f"第 {index} 項", "樣本只有一班") for index in range(41)]),
])
def test_findings_without_a_passage_in_the_text_are_refused(tmp_path, monkeypatch, report):
    async def run():
        desk = await _thesis(tmp_path, monkeypatch)
        await desk.save(desk.a, SPEC)
        desk.model.script = [report, _report([_finding("寫出樣本限制", "樣本只有一班")]), "整理如下。"]
        await desk.send(TEXT, context=await _context(desk))
        first, second = _statuses(desk)
        assert first["status"] == "failed" and first["issue"] and second["status"] == "received"
        assert [item["text"] for item in desk.result["writingAnalysis"]["observations"]] == ["寫出樣本限制"]
        # A refused report alone delivers nothing.
        desk.model.script = [report, "整理如下。"]
        await desk.send(TEXT, context=await _context(desk))
        assert "writingAnalysis" not in desk.result

    asyncio.run(run())


def test_a_comparison_needs_requirements_in_use(tmp_path, monkeypatch):
    async def run():
        desk = await _thesis(tmp_path, monkeypatch)
        await desk.save(desk.a, SPEC, enabled=False)
        desk.model.script = [_report(contradictions=[_finding("相反", "樣本只有一班")]), "整理如下。"]
        prompt = await desk.send(TEXT, context=await _context(desk))
        assert SPEC not in prompt and "writingAnalysis" not in desk.result
        assert "No saved requirements were given" in _statuses(desk)[0]["issue"]

    asyncio.run(run())


def test_a_blank_document_may_leave_every_list_empty(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        desk.a.write_text("", encoding="utf-8")
        desk.model.script = [_report(), "稿子還是空的。"]
        await desk.send(TEXT, desk.a, action=ANALYZE)
        assert not any(desk.result["writingAnalysis"].values())
        with pytest.raises(DesktopServiceError):
            await desk.send(TEXT, action=ANALYZE)

    asyncio.run(run())


def test_the_analysis_tool_belongs_to_analysis_turns(tmp_path, monkeypatch):
    async def run():
        desk = await _thesis(tmp_path, monkeypatch)
        for action, script in ((None, _report()), ({"kind": "propose"}, _report()), (ANALYZE, [("propose_requirements", {"stated": ["x"], "inferred": []})])):
            desk.model.script = [script, "好。"]
            await desk.send(TEXT, desk.a, action=action)
            (reply,) = [m.content for m in desk.model.calls[-1] if isinstance(m, ToolMessage)]
            assert "tool not available in the current mode" in reply
            assert not {"writingProposal", "writingAnalysis"} & set(desk.result)

    asyncio.run(run())
