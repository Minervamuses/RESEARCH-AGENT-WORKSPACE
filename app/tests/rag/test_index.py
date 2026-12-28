"""One project's index follows its files, whatever happened to the last run."""

import json
import threading
from pathlib import Path

import pytest

from rag import RAGConfig, apply_index, explore, get_context, has_index, plan_index, search
from rag.store import get_store
from rag.types import WorkCallbacks, work_callbacks

pytestmark = pytest.mark.usefixtures("offline_embeddings")


def _reply(prompt: str) -> str:
    folder = next(line for line in prompt.splitlines() if line.startswith("Folder: "))[8:]
    return json.dumps({"tags": ["notes", "fixture"], "summary": f"About {folder}"})


def _project(tmp_path: Path, name: str, files: dict[str, str]) -> tuple[Path, RAGConfig]:
    root = tmp_path / name
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return root, RAGConfig(persist_dir=str(tmp_path / f"{name}-index"))


def _update(root: Path, config: RAGConfig, complete=_reply):
    plan = plan_index(root, config)
    apply_index(plan, config, complete=complete)
    return plan


def _stored(config: RAGConfig) -> list[str]:
    return sorted({item["pid"] for item in get_store(config)._chroma.get()["metadatas"]})


def test_files_are_searchable_and_a_second_run_has_nothing_to_do(tmp_path):
    root, config = _project(tmp_path, "one", {
        "thesis/ch1.tex": "\\section{Pumpkin} greenhouse irrigation",
        "refs.bib": "@article{pumpkin2020, title={Pumpkin growth}}",
        "20260105/log.md": "sensor calibration notes",
    })
    assert not has_index(config)

    plan = _update(root, config)

    assert plan.added == ("20260105/log.md", "refs.bib", "thesis/ch1.tex")
    assert plan.summarize == ("", "20260105", "thesis")
    assert has_index(config) and plan_index(root, config).empty
    hit = search("greenhouse irrigation", k=1, config=config)[0]
    assert (hit.pid, hit.folder, hit.file_type, hit.category, hit.tags) == (
        "thesis/ch1.tex", "thesis", ".tex", "notes", ["notes", "fixture"])
    assert [hit.pid for hit in search("notes", date_from="2026-01-01", config=config)] == ["20260105/log.md"]
    assert {hit.pid for hit in search("notes", folder_prefix="thesis/", config=config)} == {"thesis/ch1.tex"}
    assert search("notes", category="absent", config=config) == []
    inventory = explore(config=config)
    assert inventory.categories == {"notes": 3} and inventory.date_range == (20260105, 20260105)
    assert [folder.folder for folder in inventory.folders] == ["", "20260105", "thesis"]


def test_equal_names_and_two_projects_stay_apart(tmp_path):
    one, one_config = _project(tmp_path, "one", {"a/notes.md": "alpha apples", "b/notes.md": "beta bananas"})
    two, two_config = _project(tmp_path, "two", {"a/notes.md": "gamma grapes"})
    _update(one, one_config)
    _update(two, two_config)

    assert _stored(one_config) == ["a/notes.md", "b/notes.md"]
    assert {hit.text for hit in search("apples", config=one_config)} == {"alpha apples", "beta bananas"}
    assert {hit.text for hit in search("apples", config=two_config)} == {"gamma grapes"}


def test_changed_emptied_and_deleted_files_leave_nothing_old_behind(tmp_path):
    root, config = _project(tmp_path, "one", {
        "a/long.md": "word " * 4000, "a/empty.md": "soon empty", "b/gone.md": "soon gone",
    })
    _update(root, config)
    assert get_context("a/long.md", 1, window=9, config=config).total_chunks_in_doc > 2

    (root / "a/long.md").write_text("short now", encoding="utf-8")
    (root / "a/empty.md").write_text("  \n", encoding="utf-8")
    (root / "b/gone.md").unlink()
    plan = _update(root, config)

    assert (plan.added, plan.changed, plan.removed) == ((), ("a/long.md",), ("a/empty.md", "b/gone.md"))
    assert plan.summarize == ("a",)
    assert _stored(config) == ["a/long.md"]
    context = get_context("a/long.md", 0, config=config)
    assert (context.total_chunks_in_doc, context.chunks[0].text) == (1, "short now")
    assert get_context("b/gone.md", 0, config=config) is None
    assert [folder.folder for folder in explore(config=config).folders] == ["a"]
    with pytest.raises(ValueError, match=r"Available: \[0\]"):
        get_context("a/long.md", 7, config=config)


def test_editing_a_file_does_not_pay_for_its_folder_again(tmp_path):
    root, config = _project(tmp_path, "one", {"a/x.md": "first", "a/y.md": "second"})
    _update(root, config)
    (root / "a/x.md").write_text("rewritten", encoding="utf-8")

    def unexpected(_prompt):
        raise AssertionError("no summary is due")

    plan = _update(root, config, complete=unexpected)
    assert plan.changed == ("a/x.md",) and plan.summarize == ()


def test_a_failed_summary_keeps_the_finished_ones(tmp_path):
    root, config = _project(tmp_path, "one", {"a/x.md": "first", "b/y.md": "second"})
    a_done = threading.Event()

    def complete(prompt):
        if "Folder: b" in prompt:
            a_done.wait(5)
            raise RuntimeError("provider refused")
        reply = _reply(prompt)
        a_done.set()
        return reply

    with pytest.raises(RuntimeError, match="provider refused"):
        _update(root, config, complete=complete)
    plan = plan_index(root, config)
    assert plan.summarize == ("b",) and plan.added == ("a/x.md", "b/y.md")
    apply_index(plan, config, complete=_reply)
    assert plan_index(root, config).empty and _stored(config) == ["a/x.md", "b/y.md"]


def test_an_interrupted_write_is_finished_by_the_next_run(tmp_path, monkeypatch):
    root, config = _project(tmp_path, "one", {"a/x.md": "first apples", "b/y.md": "second pears"})
    _update(root, config)
    (root / "a/x.md").write_text("third plums", encoding="utf-8")
    (root / "b/y.md").write_text("fourth figs", encoding="utf-8")
    store, replace = get_store(config), get_store(config).replace

    def stop_in_b(pids, chunks):
        if pids == ["b/y.md"]:
            store.delete(pids)
            raise RuntimeError("process ended")
        replace(pids, chunks)

    monkeypatch.setattr(store, "replace", stop_in_b)
    with pytest.raises(RuntimeError, match="process ended"):
        _update(root, config)
    monkeypatch.setattr(store, "replace", replace)

    plan = _update(root, config)
    assert (plan.added, plan.changed) == ((), ("b/y.md",))
    assert {hit.text for hit in search("fruit", config=config)} == {"third plums", "fourth figs"}


def test_a_file_deleted_after_a_failed_run_leaves_no_text_behind(tmp_path, monkeypatch):
    root, config = _project(tmp_path, "one", {"a/x.md": "first apples", "b/y.md": "old secret"})
    _update(root, config)
    (root / "a/x.md").write_text("third plums", encoding="utf-8")
    (root / "b/y.md").write_text("fourth figs", encoding="utf-8")
    store, replace = get_store(config), get_store(config).replace

    def refuse(_pids, _chunks):
        raise ConnectionError("Ollama is not running")

    monkeypatch.setattr(store, "replace", refuse)
    with pytest.raises(ConnectionError):
        _update(root, config)
    monkeypatch.setattr(store, "replace", replace)
    (root / "b/y.md").unlink()

    assert _update(root, config).removed == ("b/y.md",)
    assert _stored(config) == ["a/x.md"]


def test_a_first_run_that_stored_nothing_is_not_an_index(tmp_path, monkeypatch):
    root, config = _project(tmp_path, "one", {"a/x.md": "first apples"})

    def refuse(_pids, _chunks):
        raise ConnectionError("Ollama is not running")

    with monkeypatch.context() as patch:
        patch.setattr(get_store(config), "replace", refuse)
        with pytest.raises(ConnectionError):
            _update(root, config)
    assert not has_index(config) and search("apples", config=config) == []
    _update(root, config)
    assert has_index(config)


def test_a_folder_that_may_not_be_read_does_not_stop_the_rest(tmp_path):
    root, config = _project(tmp_path, "one", {"a/x.md": "first apples", "locked/y.md": "hidden"})
    (root / "locked").chmod(0)
    try:
        assert _update(root, config).added == ("a/x.md",)
    finally:
        (root / "locked").chmod(0o755)


def test_stop_ends_the_run_and_the_next_one_continues(tmp_path):
    class Stopped(BaseException):
        pass

    root, config = _project(tmp_path, "one", {f"{name}/x.md": f"text {name}" for name in "abc"})
    seen = []

    def check():
        if seen:
            raise Stopped

    plan = plan_index(root, config)
    token = work_callbacks.set(WorkCallbacks(check_cancelled=check, request_stop=lambda: None, run_async=None))
    try:
        with pytest.raises(Stopped):
            apply_index(plan, config, complete=_reply,
                        progress=lambda done, total: seen.append(done) if done == 4 else None)
    finally:
        work_callbacks.reset(token)
    left = plan_index(root, config)
    assert not left.added and 0 < len(left.changed) < 3
    _update(root, config)
    assert plan_index(root, config).empty and len(_stored(config)) == 3


def test_other_settings_or_a_lost_record_rebuild_the_store(tmp_path):
    root, config = _project(tmp_path, "one", {"a/x.md": "word " * 3000})
    _update(root, config)
    before = get_context("a/x.md", 0, config=config).total_chunks_in_doc
    smaller = RAGConfig(persist_dir=config.persist_dir, chunk_size=200, chunk_overlap=0)

    plan = plan_index(root, smaller)
    assert plan.rebuild and plan.added == ("a/x.md",) and plan.summarize == ()
    apply_index(plan, smaller, complete=_reply)
    assert get_context("a/x.md", 0, config=smaller).total_chunks_in_doc > before
    assert plan_index(root, smaller).empty

    (Path(config.persist_dir) / "index.json").write_text("{broken", encoding="utf-8")
    assert not has_index(smaller)
    (root / "a/x.md").unlink()
    (root / "a/z.md").write_text("only this", encoding="utf-8")
    _update(root, smaller)
    assert _stored(smaller) == ["a/z.md"]


def test_what_is_never_read(tmp_path):
    root, config = _project(tmp_path, "one", {
        "kept.md": "kept", "node_modules/x.md": "no", ".hidden/x.md": "no", "secret/x.md": "no",
        "photo.png": "no", "big.csv": "1,2\n" * 300_000,
    })
    (root / "latin.txt").write_bytes(b"caf\xe9")
    (tmp_path / "outside.md").write_text("outside", encoding="utf-8")
    (root / "link.md").symlink_to(tmp_path / "outside.md")

    plan = plan_index(root, config, exclude=lambda path: path.name == "secret")

    assert plan.added == ("kept.md",) and plan.too_large == ("big.csv",)


def test_text_that_quotes_a_control_token_or_mixes_scripts_is_kept_whole(tmp_path):
    text = "模型看到 <|endoftext|> 時會停止。" * 400
    root, config = _project(tmp_path, "one", {"a.md": text})
    _update(root, config)
    context = get_context("a.md", 1, window=1, config=config)
    assert all("\ufffd" not in chunk.text and chunk.text in text for chunk in context.chunks)
