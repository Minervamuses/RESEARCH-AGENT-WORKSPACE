"""Framework-neutral data types for the public API."""

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, TypeVar


_T = TypeVar("_T")


@dataclass(frozen=True)
class WorkCallbacks:
    """Optional host callbacks for one cancellable synchronous operation."""

    check_cancelled: Callable[[], None]
    request_stop: Callable[[], None]
    run_async: Callable[[Callable[[], Awaitable[Any]]], Any]


work_callbacks: ContextVar[WorkCallbacks | None] = ContextVar("rag_work_callbacks", default=None)


def check_cancelled() -> None:
    """Check the current host operation without depending on an agent runtime."""
    callbacks = work_callbacks.get()
    if callbacks is not None:
        callbacks.check_cancelled()


def invoke_provider(sync_call: Callable[[], _T], async_call: Callable[[], Awaitable[_T]]) -> _T:
    """Keep ordinary sync callers unchanged; let a scoped host own async waits."""
    callbacks = work_callbacks.get()
    if callbacks is None:
        return sync_call()
    callbacks.check_cancelled()
    return callbacks.run_async(async_call)


@dataclass(frozen=True)
class Hit:
    """A single retrieval hit."""

    pid: str
    """Document identifier: the file's path in the project."""
    chunk_id: int
    """Zero-based chunk ordinal within the source document."""
    text: str
    """Chunk text as stored in the index."""
    file_path: str
    """Source file path relative to the project."""
    category: str | None = None
    """Primary folder tag used as the high-level category, when available."""
    file_type: str | None = None
    """Source file extension such as `.md` or `.py`, when available."""
    folder: str | None = None
    """Source folder relative to the project."""
    date: int = 0
    """Date encoded as `YYYYMMDD`; `0` means no date folder was found on disk."""
    tags: list[str] = field(default_factory=list)
    """The folder's tags."""


@dataclass(frozen=True)
class FolderSummary:
    """Tags and summary of one indexed folder."""

    folder: str
    """Folder path relative to the project."""
    category: str
    """Primary folder tag used as the folder category."""
    tags: list[str]
    """All tags of the folder."""
    summary: str
    """Model-written folder summary."""


@dataclass(frozen=True)
class Inventory:
    """Summary of what the index contains."""

    categories: dict[str, int]
    """Number of folders per category."""
    tags: list[str]
    """Sorted unique tags."""
    date_range: tuple[int, int] | None
    """Inclusive `(min_date, max_date)` as `YYYYMMDD` ints, or `None`."""
    folders: list[FolderSummary]
    """Folder summaries, optionally filtered by category."""


@dataclass(frozen=True)
class ContextChunk:
    """A single chunk in a document context window."""

    chunk_id: int
    """Zero-based chunk ordinal within the source document."""
    text: str
    """Chunk text as stored in the index."""
    is_target: bool
    """Whether this chunk is the requested target chunk."""


@dataclass(frozen=True)
class ContextWindow:
    """A chunk plus its neighbours within the same document."""

    pid: str
    """Stable document identifier shared by every chunk in the window."""
    target_chunk_id: int
    """Chunk id requested by the caller."""
    chunks: list[ContextChunk]
    """Ordered chunks included in the bounded context window."""
    total_chunks_in_doc: int
    """Total number of chunks stored for the source document."""
