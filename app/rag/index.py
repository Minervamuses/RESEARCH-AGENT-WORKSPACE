"""Bring one project's index in line with its files.

``plan_index`` compares and changes nothing; ``apply_index`` carries out what
the plan lists. ``index.json`` records which version of each file the store
holds. A file leaves the record before its chunks change and returns after they
are written, so an interrupted run is finished by the next one.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from langchain_core.documents import Document

from rag.chunker.token import TokenChunker
from rag.collect import collect_files
from rag.config import RAGConfig
from rag.store import get_store
from rag.summaries import summarize_folder
from rag.types import check_cancelled

_FORMAT = 1
_SUMMARY_WORKERS = 4


@dataclass(frozen=True)
class IndexPlan:
    """What an index run would do. Paths are relative to the project."""

    added: tuple[str, ...]
    changed: tuple[str, ...]
    removed: tuple[str, ...]
    summarize: tuple[str, ...]
    """Folders whose summary is missing or was written for other files ("" is the project itself)."""
    too_large: tuple[str, ...]
    rebuild: bool
    """The store was built with other settings and is written anew."""
    texts: dict[str, str] = field(repr=False)

    @property
    def empty(self) -> bool:
        return not (self.added or self.changed or self.removed or self.summarize)


@dataclass(frozen=True)
class IndexResult:
    files: int
    chunks: int


def _settings(config: RAGConfig) -> dict[str, Any]:
    """The settings that decide what a stored chunk looks like."""
    return {
        "embedModel": config.embed_model, "encoding": config.encoding_model,
        "chunkSize": config.chunk_size, "chunkOverlap": config.chunk_overlap,
    }


def read_record(config: RAGConfig) -> dict[str, Any]:
    """``index.json``, or an empty record when there is no usable index."""
    empty = {"format": _FORMAT, "settings": _settings(config), "files": {}, "folders": {}}
    if not (Path(config.persist_dir) / "chroma.sqlite3").is_file():
        return empty
    try:
        record = json.loads(config.record_path().read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {**empty, "settings": None}
    return record if isinstance(record, dict) and record.get("format") == _FORMAT else {**empty, "settings": None}


def has_index(config: RAGConfig) -> bool:
    return any(entry["sha256"] for entry in read_record(config)["files"].values())


def _write_record(config: RAGConfig, record: dict[str, Any]) -> None:
    path = config.record_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, indent=1)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _folder(name: str) -> str:
    parent = PurePosixPath(name).parent.as_posix()
    return "" if parent == "." else parent


def _by_folder(names) -> dict[str, list[str]]:
    folders: dict[str, list[str]] = {}
    for name in sorted(names, key=lambda name: (_folder(name), name)):
        folders.setdefault(_folder(name), []).append(name)
    return folders


def plan_index(
    root: Path, config: RAGConfig, *, exclude: Callable[[Path], bool] = lambda _path: False,
) -> IndexPlan:
    """Compare the files under *root* with the index in ``config.persist_dir``."""
    texts, too_large = collect_files(root, exclude=exclude)
    record = read_record(config)
    rebuild = record["settings"] != _settings(config)
    stored = {} if rebuild else record["files"]
    return IndexPlan(
        added=tuple(name for name in sorted(texts) if name not in stored),
        changed=tuple(name for name in sorted(texts)
                      if name in stored and stored[name]["sha256"] != _digest(texts[name])),
        removed=tuple(name for name in sorted(stored) if name not in texts),
        summarize=tuple(
            folder for folder, names in _by_folder(texts).items()
            if record["folders"].get(folder, {}).get("files") != [PurePosixPath(name).name for name in names]
        ),
        too_large=tuple(too_large),
        rebuild=rebuild,
        texts=texts,
    )


def _summarize(
    plan: IndexPlan, record: dict[str, Any], complete: Callable[[str], str], step: Callable[[], None],
) -> None:
    """Add the folder summaries to *record*; those that finished stay there when one fails."""
    folders = _by_folder(plan.texts)

    def summarize(folder: str) -> dict:
        check_cancelled()
        named = {PurePosixPath(name).name: plan.texts[name] for name in folders[folder]}
        return {**summarize_folder(folder, named, complete), "files": list(named)}

    with ThreadPoolExecutor(max_workers=_SUMMARY_WORKERS) as executor:
        futures = {folder: executor.submit(copy_context().run, summarize, folder) for folder in plan.summarize}
        failure: BaseException | None = None
        for folder, future in futures.items():
            try:
                if failure is None or not future.cancel():
                    record["folders"][folder] = future.result()
                    step()
            except BaseException as exc:
                failure = failure or exc
    if failure is not None:
        raise failure


def apply_index(
    plan: IndexPlan, config: RAGConfig, *, complete: Callable[[str], str],
    progress: Callable[[int, int], None] | None = None,
) -> IndexResult:
    """Carry out *plan*. *complete* sends one prompt to a model and returns its text.

    *progress* receives the number of folders done and in total, summaries and
    files counted separately.
    """
    pending = _by_folder((*plan.added, *plan.changed))
    total, done = len(plan.summarize) + len(pending), 0

    def step() -> None:
        nonlocal done
        done += 1
        if progress is not None:
            progress(done, total)

    record = read_record(config)
    Path(config.persist_dir).mkdir(parents=True, exist_ok=True, mode=0o700)
    store = get_store(config)
    if plan.rebuild:
        store.clear()
        record.update(settings=_settings(config), files={})
    try:
        _summarize(plan, record, complete, step)
    finally:
        # Each summary is a paid request; keep the ones that arrived.
        _write_record(config, record)

    check_cancelled()
    store.delete(list(plan.removed))
    for name in plan.removed:
        record["files"].pop(name, None)
    for names in pending.values():
        # Named before anything is written: if this run ends early and the file is
        # gone by the next one, that run still knows to remove its chunks.
        record["files"].update({name: {"sha256": None} for name in names})
    live = _by_folder(plan.texts)
    record["folders"] = {folder: value for folder, value in record["folders"].items() if folder in live}
    _write_record(config, record)

    chunker, chunks_written = TokenChunker(config), 0
    for folder, names in pending.items():
        check_cancelled()
        chunks: list[Document] = []
        for name in names:
            found = chunker.chunk(plan.texts[name], name)
            for chunk in found:
                chunk.metadata.update(
                    folder=folder, file_type=PurePosixPath(name).suffix.lower(), date=folder_date(folder),
                )
            chunks.extend(found)
        store.replace(names, chunks)
        for name in names:
            record["files"][name] = {"sha256": _digest(plan.texts[name])}
        _write_record(config, record)
        chunks_written += len(chunks)
        step()
    return IndexResult(files=len(plan.added) + len(plan.changed), chunks=chunks_written)


def folder_date(folder: str) -> int:
    """``YYYYMMDD`` from a dated folder in the path, or 0."""
    return next((int(part) for part in PurePosixPath(folder).parts if len(part) == 8 and part.isascii() and part.isdigit()), 0)
