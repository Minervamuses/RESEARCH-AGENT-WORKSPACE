"""Read one project's index: search, inventory and context."""

from __future__ import annotations

from langchain_core.documents import Document

from rag.config import RAGConfig
from rag.filters import build_where
from rag.index import folder_date, read_record
from rag.store import get_store
from rag.types import ContextChunk, ContextWindow, FolderSummary, Hit, Inventory


def _category(summary: dict) -> str:
    tags = summary.get("tags") or []
    return tags[0] if tags else "unknown"


def _hit(chunk: Document, folders: dict[str, dict]) -> Hit:
    metadata = dict(chunk.metadata)
    summary = folders.get(metadata["folder"], {})
    return Hit(
        pid=metadata["pid"], chunk_id=metadata["chunk_id"], text=chunk.page_content,
        file_path=metadata["pid"], category=_category(summary), file_type=metadata["file_type"],
        folder=metadata["folder"], date=metadata["date"], tags=list(summary.get("tags") or []),
    )


def search(
    query: str,
    *,
    k: int = 5,
    folder_prefix: str | None = None,
    category: str | None = None,
    file_type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    config: RAGConfig | None = None,
) -> list[Hit]:
    """Return the *k* chunks closest in meaning to *query*.

    ``folder_prefix`` matches the start of the folder path and ``category`` a
    folder's first tag; both are resolved to folders before the search, so they
    never cost results. Dates are ``YYYY-MM-DD`` and refer to a ``YYYYMMDD``
    folder in the path; a file outside one never matches a date.
    """
    config = config or RAGConfig()
    record = read_record(config)
    if not record["files"]:
        return []
    folders = record["folders"]
    chosen = None
    if folder_prefix is not None or category is not None:
        prefix = (folder_prefix or "").rstrip("/")
        chosen = [folder for folder, summary in folders.items()
                  if folder.startswith(prefix) and category in (None, _category(summary))]
        if not chosen:
            return []
    where = build_where(folders=chosen, file_type=file_type, date_from=date_from, date_to=date_to)
    return [_hit(chunk, folders) for chunk in get_store(config).search(query, k, where)]


def explore(*, category: str | None = None, config: RAGConfig | None = None) -> Inventory:
    """Return the index's folders with their tags and summaries.

    ``category`` narrows only ``folders``; the other fields describe the whole
    index.
    """
    folders = read_record(config or RAGConfig())["folders"]
    categories: dict[str, int] = {}
    for summary in folders.values():
        categories[_category(summary)] = categories.get(_category(summary), 0) + 1
    dates = [date for date in map(folder_date, folders) if date]
    return Inventory(
        categories=categories,
        tags=sorted({tag for summary in folders.values() for tag in summary["tags"]}),
        date_range=(min(dates), max(dates)) if dates else None,
        folders=[
            FolderSummary(folder=folder, category=_category(summary), tags=list(summary["tags"]),
                          summary=summary["summary"])
            for folder, summary in sorted(folders.items()) if category in (None, _category(summary))
        ],
    )


def get_context(
    pid: str, chunk_id: int, *, window: int = 1, config: RAGConfig | None = None,
) -> ContextWindow | None:
    """Return a chunk with up to 3 neighbours on each side, or ``None`` for an unknown document.

    Raises ``ValueError`` listing the chunk ids when the document has no such chunk.
    """
    config = config or RAGConfig()
    if pid not in read_record(config)["files"]:
        return None
    chunks = get_store(config).document(pid)
    ids = [chunk.metadata["chunk_id"] for chunk in chunks]
    if chunk_id not in ids:
        raise ValueError(f"chunk_id={chunk_id} not found in pid={pid!r}. Available: {ids}")
    window = min(max(window, 0), 3)
    target = ids.index(chunk_id)
    return ContextWindow(
        pid=pid,
        target_chunk_id=chunk_id,
        chunks=[
            ContextChunk(chunk_id=chunk.metadata["chunk_id"], text=chunk.page_content,
                         is_target=chunk.metadata["chunk_id"] == chunk_id)
            for chunk in chunks[max(0, target - window):target + window + 1]
        ],
        total_chunks_in_doc=len(chunks),
    )
