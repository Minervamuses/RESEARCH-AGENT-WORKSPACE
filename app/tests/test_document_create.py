"""Creating a new document together with the requirements the author adopted for it."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from types import SimpleNamespace

import pytest

from agent.desktop.documents import DocumentError, DocumentWorkspace
from agent.desktop.errors import DesktopServiceError
from agent.desktop.protocol import validate_result_data
from agent.desktop.writing_spec import WritingSpecError, WritingSpecStore
from desktop_support import _service

SPEC = "學生會 Python。\n每節附可執行範例🙂"
BODY = "# 第一課🙂\r\n\r\n先安裝 PyTorch。\r\n"


class _Approver:
    """Answers each approval, optionally after changing something on disk."""

    request_id = "create-1"

    def __init__(self, service, approve=True, before=None):
        self.service, self.approve, self.before, self.seen, self.tasks = service, approve, before, [], []

    def __call__(self, event, data):
        if event != "approval.required":
            return
        self.seen.append(data)
        if self.before is not None:
            self.before()
        self.tasks.append(asyncio.create_task(self.service.dispatch("approval.resolve", {
            "approvalId": data["approvalId"], "parentRequestId": data["parentRequestId"],
            "turnId": data["turnId"], "approved": self.approve,
        })))


async def _open(tmp_path, *, mode="bypass"):
    root = tmp_path / "project"
    root.mkdir(exist_ok=True)
    service = _service(tmp_path / "desk")
    preview = await service.dispatch("workspace.select", {"rootPath": str(root), "action": "inspect"})
    if preview["status"] == "ready":
        project = await service.dispatch("workspace.select", {"rootPath": str(root), "action": "open"})
    else:
        project = await service.dispatch("workspace.select", {
            "rootPath": str(root), "action": "initialize",
            "historyDirectory": preview["historyDirectory"], "expectedFingerprint": preview["researchFingerprint"],
        })
    service._permission_mode = mode
    return SimpleNamespace(service=service, root=root, history=project["historyDirectory"])


def _params(path="lecture.md", text=BODY, requirements=SPEC, operation=None):
    return {
        "operationId": operation or uuid.uuid4().hex, "path": path, "text": text,
        **({} if requirements is None else {"requirements": requirements}),
    }


async def _create(desk, params, sink=None):
    result = await desk.service.dispatch("document.create", params, event_sink=sink)
    validate_result_data("document.create", result)
    return result


async def _refused(desk, params, words, sink=None):
    """The request fails and leaves every file, link and saved requirement as it was."""
    before = _tree(desk)
    with pytest.raises(DesktopServiceError) as failure:
        await _create(desk, params, sink)
    assert words in str(failure.value)
    assert _tree(desk) == before


def _tree(desk):
    from pathlib import Path

    files = [item for base in (desk.root, Path(desk.history)) for item in base.rglob("*") if "conversations" not in item.parts]
    return {str(item): os.readlink(item) if item.is_symlink() else item.read_bytes() for item in files if item.is_symlink() or item.is_file()}


@pytest.mark.parametrize(("name", "text"), [
    ("lecture.md", BODY), ("notes/課程.tex", "\\section{第一課}\n先安裝 PyTorch。"), ("long.markdown", "x"),
])
def test_text_and_requirements_are_stored_exactly_as_confirmed(tmp_path, name, text):
    async def run():
        desk = await _open(tmp_path)
        (desk.root / "notes").mkdir()
        result = await _create(desk, _params(name, text))
        path = desk.root / name
        assert path.read_bytes() == text.encode("utf-8")
        assert result["document"] == await desk.service.dispatch("document.open", {"path": str(path)})
        saved = await desk.service.dispatch("document.get_writing", {"path": str(path)})
        assert result["writing"] == saved and (saved["status"], saved["enabled"], saved["text"]) == ("saved", True, SPEC)
        assert "issue" not in result

    asyncio.run(run())


def test_without_requirements_only_the_document_is_created(tmp_path):
    async def run():
        desk = await _open(tmp_path)
        before = _tree(desk)
        assert set(await _create(desk, _params(requirements=None))) == {"document"}
        assert set(_tree(desk)) - set(before) == {str(desk.root / "lecture.md")}

    asyncio.run(run())


def test_unusable_requests_create_nothing_in_either_mode(tmp_path):
    async def run():
        desk = await _open(tmp_path)
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "kept.md").write_text("外部", encoding="utf-8")
        (desk.root / "taken.md").write_text("原稿", encoding="utf-8")
        (desk.root / "folder.md").mkdir()
        (desk.root / "way-out").symlink_to(outside)
        (desk.root / "link.md").symlink_to(outside / "kept.md")
        (desk.root / "dangling.md").symlink_to(outside / "new.md")
        for mode in ("bypass", "ask"):
            desk.service._permission_mode = mode
            for path, words in (
                ("taken.md", "already exists"), ("folder.md", "already exists"), ("link.md", "already exists"),
                ("dangling.md", "already exists"), ("../new.md", "folder of the opened project"),
                (str(outside / "new.md"), "folder of the opened project"), ("way-out/new.md", "folder of the opened project"),
                ("missing/new.md", "folder"), ("notes.txt", ".md"), (".md", ".md"), ("lecture.md/..", ".md"), ("a\0.md", ""),
            ):
                await _refused(desk, _params(path), words)
            await _refused(desk, _params(text=" \n"), "no text")
            await _refused(desk, _params(text="字" * 400_000), "exceeds")
            await _refused(desk, _params(text="\ud800"), "UTF-8")
            await _refused(desk, _params(requirements=" \n"), "cannot be empty")
            await _refused(desk, _params(requirements="字" * 11_000), "exceed")
        assert (outside / "kept.md").read_text(encoding="utf-8") == "外部" and not (outside / "new.md").exists()

    asyncio.run(run())


def test_every_citation_key_of_a_new_document_must_be_known(tmp_path):
    async def run():
        desk = await _open(tmp_path)
        library = desk.root / "references.json"
        await _refused(desk, _params(text="見 [@smith2020]。"), "smith2020")
        library.write_text(json.dumps([{"id": "smith2020", "type": "book", "title": "書"}], ensure_ascii=False), encoding="utf-8")
        await _refused(desk, _params(text="見 [@smith2020; @lee2021]。"), "lee2021")
        await _refused(desk, _params("a.tex", "見 \\cite{lee2021}。"), "lee2021")
        await _create(desk, _params(text="見 [@smith2020]，[CITE: 找不到的來源]。"))

    asyncio.run(run())


def test_ask_names_the_file_and_a_denial_or_late_file_creates_nothing(tmp_path):
    async def run():
        desk = await _open(tmp_path, mode="ask")
        params = _params()
        path = desk.root / "lecture.md"
        deny = _Approver(desk.service, approve=False)
        await _refused(desk, params, "no write occurred", deny)
        (asked,) = deny.seen
        assert (asked["operation"], asked["targetPath"]) == ("document.create", str(path))
        assert "requirements" in asked["description"]
        # Without anyone to ask, nothing is created either.
        await _refused(desk, params, "no write occurred")

        late = _Approver(desk.service, before=lambda: path.write_text("別人的稿", encoding="utf-8"))
        with pytest.raises(DesktopServiceError, match="already exists"):
            await _create(desk, params, late)
        assert path.read_text(encoding="utf-8") == "別人的稿"
        assert (await desk.service.dispatch("document.get_writing", {"path": str(path)}))["status"] == "none"
        path.unlink()

        # The same operation may be asked again after a refusal, because it wrote nothing.
        result = await _create(desk, params, _Approver(desk.service))
        assert result["writing"]["text"] == SPEC

    asyncio.run(run())


def test_a_file_that_appears_after_the_last_check_is_not_replaced(tmp_path, monkeypatch):
    workspace = DocumentWorkspace()
    workspace.select_root(str(tmp_path))
    monkeypatch.setattr("agent.desktop.documents.os.path.lexists", lambda _path: False)
    (tmp_path / "a.md").write_text("原稿", encoding="utf-8")
    (tmp_path / "b.md").symlink_to(tmp_path / "elsewhere.md")
    for name in ("a.md", "b.md"):
        with pytest.raises(DocumentError, match="already exists"):
            workspace.create(name, BODY)
    assert (tmp_path / "a.md").read_text(encoding="utf-8") == "原稿" and not (tmp_path / "elsewhere.md").exists()


def test_requirements_left_at_the_path_are_a_conflict(tmp_path):
    async def run():
        desk = await _open(tmp_path)
        path = desk.root / "lecture.md"
        await _create(desk, _params())
        path.rename(desk.root / "moved.md")
        await _refused(desk, _params(requirements="另一組要求"), "Requirements saved earlier")
        await _refused(desk, _params(requirements=None), "Requirements saved earlier")
        # Damaged ones as well: nothing is guessed about them.
        (record,) = (desk.root / desk.history / "writing").glob("*.json")
        record.write_bytes(b"{")
        await _refused(desk, _params(), "Requirements saved earlier")

    asyncio.run(run())


def test_a_failed_requirements_save_is_retried_with_the_bound_version(tmp_path, monkeypatch):
    async def run():
        desk = await _open(tmp_path)
        path = desk.root / "lecture.md"
        params = _params()

        def fail(*_args, **_kwargs):
            raise WritingSpecError("The disk is full.")

        with monkeypatch.context() as broken:
            broken.setattr(WritingSpecStore, "save", fail)
            first = await _create(desk, params)
        assert "were not saved. The disk is full." in first["issue"] and "writing" not in first
        assert path.read_bytes() == BODY.encode("utf-8")
        # An edited proposal is not this operation, and the file is not written again.
        await _refused(desk, {**params, "requirements": "後來改過的要求"}, "other content")
        await _refused(desk, {**params, "text": "後來改過的正文"}, "other content")
        await _refused(desk, _params(requirements="後來改過的要求"), "already exists")

        modified = path.stat().st_mtime_ns
        second = await _create(desk, params)
        assert second["writing"]["text"] == SPEC and second["document"] == first["document"]
        assert path.stat().st_mtime_ns == modified
        # A repeated request reports the same result and does not bring back what the author cleared.
        await desk.service.dispatch("document.clear_writing", {"path": str(path), "expectedVersion": second["writing"]["version"]})
        assert await _create(desk, params) == second
        assert (await desk.service.dispatch("document.get_writing", {"path": str(path)}))["status"] == "none"

    asyncio.run(run())


def test_a_retry_leaves_later_changes_alone(tmp_path, monkeypatch):
    async def run():
        desk = await _open(tmp_path)
        path = desk.root / "lecture.md"

        async def half_done(params):
            with monkeypatch.context() as broken:
                broken.setattr(WritingSpecStore, "read", lambda self, path: (_ for _ in ()).throw(WritingSpecError("Unreadable.")) if path.exists() else {"status": "none"})
                assert "issue" in await _create(desk, params)
            return params

        params = await half_done(_params())
        path.write_text("作者接著改的稿", encoding="utf-8")
        await _refused(desk, params, "changed after it was created")
        path.unlink()
        await _refused(desk, params, "unavailable")

        params = await half_done(_params())
        await desk.service.dispatch("document.save_writing", {"path": str(path), "text": "作者另外存的", "enabled": True, "expectedVersion": None})
        before = _tree(desk)
        assert "other requirements" in (await _create(desk, params))["issue"]
        assert _tree(desk) == before

    asyncio.run(run())


def test_after_a_restart_an_existing_file_is_kept_and_reported(tmp_path):
    async def run():
        params = _params()
        await _create(await _open(tmp_path), params)
        await _refused(await _open(tmp_path), params, "already exists")

    asyncio.run(run())


def test_a_failed_write_leaves_no_file(tmp_path, monkeypatch):
    async def run():
        desk = await _open(tmp_path)
        params = _params()

        def full(_descriptor):
            raise OSError(28, "No space left on device")

        with monkeypatch.context() as broken:
            broken.setattr("agent.desktop.documents.os.fsync", full)
            await _refused(desk, params, "no file was kept")
        assert (await _create(desk, params))["writing"]["text"] == SPEC

    asyncio.run(run())


def test_creation_waits_for_the_running_turn(tmp_path):
    async def run():
        desk = await _open(tmp_path)
        desk.service._turn_active = True
        await _refused(desk, _params(), "active turn")

    asyncio.run(run())


def test_the_returned_snapshot_opens_and_saves_in_the_editor(tmp_path):
    async def run():
        desk = await _open(tmp_path)
        snapshot = (await _create(desk, _params()))["document"]
        assert snapshot["diskFingerprint"] == hashlib.sha256(BODY.encode("utf-8")).hexdigest()
        saved = await desk.service.dispatch("document.save", {"documentContext": {**snapshot, "sourceText": BODY + "再一句。\r\n", "editorRevision": 1}})
        assert saved["status"] == "saved"

    asyncio.run(run())
