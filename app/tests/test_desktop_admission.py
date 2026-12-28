"""One table decides which operation may start while another one runs."""

from __future__ import annotations

import asyncio

import pytest

from agent.conversations import ConversationRepository
from agent.desktop.errors import DesktopServiceError
from agent.desktop.protocol import CONTRACT
from agent.desktop.service import METHOD_CLASS
from desktop_support import _open_test_project, _service


def test_every_contract_method_has_one_class():
    assert set(METHOD_CLASS) == {method["name"] for method in CONTRACT["methods"]}


def _allowed(service, method: str) -> str | None:
    """None when the method may start, otherwise the refusal's code."""
    try:
        service._admit(method)
    except DesktopServiceError as error:
        assert error.retryable or "Open a research project" in str(error)
        return error.code
    return None


# state of the slot -> what each class gets there
_EXPECTED = {
    "idle": dict.fromkeys(("control", "local", "history", "step", "turn", "exclusive")),
    "turn": {"control": None, "local": None, "history": "BUSY_TURN", "step": None,
             "turn": "BUSY_TURN", "exclusive": "BUSY_TURN"},
    "bibliography.add": {"control": None, "local": None, "history": None, "step": "SESSION_NOT_READY",
                         "turn": "SESSION_NOT_READY", "exclusive": "SESSION_NOT_READY"},
    "workspace.select": {"control": None, **dict.fromkeys(
        ("local", "history", "step", "turn", "exclusive"), "SESSION_NOT_READY")},
}


@pytest.mark.parametrize("state", _EXPECTED)
def test_admission_follows_the_table(tmp_path, state):
    service = _service(tmp_path)
    asyncio.run(_open_test_project(service, tmp_path / "project"))
    service._turn_active = state == "turn"
    service._operation = state if "." in state else None
    assert {method: _allowed(service, method) for method in METHOD_CLASS} == {
        method: _EXPECTED[state][kind] for method, kind in METHOD_CLASS.items()
    }


def test_only_control_and_choosing_a_project_work_without_one(tmp_path):
    service = _service(tmp_path)
    allowed = {method for method in METHOD_CLASS if _allowed(service, method) is None}
    assert allowed == {
        *(method for method, kind in METHOD_CLASS.items() if kind == "control"),
        "workspace.select", "extensions.preview",
    }


def test_an_operation_names_itself_and_frees_the_slot_even_when_it_fails(tmp_path, monkeypatch):
    async def run():
        service = _service(tmp_path)
        await _open_test_project(service, tmp_path / "project")
        started, release = asyncio.Event(), asyncio.Event()

        async def slow(_params, _sink):
            started.set()
            await release.wait()
            raise DesktopServiceError("PROTOCOL_INVALID", "fixture failure")

        monkeypatch.setattr(service, "_bibliography_add", slow)
        adding = asyncio.create_task(service.dispatch("bibliography.add", {}))
        await started.wait()
        with pytest.raises(DesktopServiceError, match=r"\(bibliography\.add\)"):
            await service.dispatch("session.create", {"loadMcp": False})
        assert (await service.dispatch("research.status", {
            "projectId": service._selected_project_id, "refresh": False,
        }))["projectId"] == service._selected_project_id
        release.set()
        with pytest.raises(DesktopServiceError, match="fixture failure"):
            await adding
        assert _allowed(service, "session.create") is None

    asyncio.run(run())


def test_a_conversation_deleted_during_the_scan_is_simply_absent(tmp_path, monkeypatch):
    repository = ConversationRepository(tmp_path)
    (tmp_path / ("a" * 12 + "4" + "a" * 3 + "8" + "a" * 15 + ".json")).write_text("{}")
    read = repository.load_optional

    def deleted_first(conversation_id):
        repository.path_for(conversation_id).unlink()
        return read(conversation_id)

    monkeypatch.setattr(repository, "load_optional", deleted_first)
    result = repository.scan()
    assert (result.summaries, result.issues) == ((), ())
