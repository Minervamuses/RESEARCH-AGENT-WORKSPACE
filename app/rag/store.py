"""The chunks of one index, in Chroma."""

from __future__ import annotations

import threading

from langchain_core.documents import Document

from rag.config import RAGConfig
from rag.embedder.ollama import OllamaEmbedder
from rag.types import check_cancelled

COLLECTION = "knowledge"
_ADD_BATCH = 256

_stores: dict[str, ChunkStore] = {}
_stores_lock = threading.Lock()


class ChunkStore:
    """Chunks by document id (``pid``) and position (``chunk_id``)."""

    def __init__(self, config: RAGConfig):
        from langchain_chroma import Chroma

        self._chroma = Chroma(
            collection_name=COLLECTION,
            embedding_function=OllamaEmbedder(config),
            persist_directory=config.persist_dir,
        )

    def replace(self, pids: list[str], chunks: list[Document]) -> None:
        """Make *chunks* the only content of the documents *pids*."""
        self.delete(pids)
        for start in range(0, len(chunks), _ADD_BATCH):
            check_cancelled()
            batch = chunks[start:start + _ADD_BATCH]
            self._chroma.add_documents(
                batch, ids=[f"{chunk.metadata['pid']}#{chunk.metadata['chunk_id']}" for chunk in batch],
            )

    def delete(self, pids: list[str]) -> None:
        if not pids:
            return
        found = self._chroma.get(where={"pid": {"$in": list(pids)}}, include=[])
        if found["ids"]:
            self._chroma.delete(ids=found["ids"])

    def clear(self) -> None:
        self._chroma.reset_collection()

    def document(self, pid: str) -> list[Document]:
        """Every chunk of one document, in order."""
        found = self._chroma.get(where={"pid": pid})
        chunks = [Document(page_content=text, metadata=metadata)
                  for text, metadata in zip(found["documents"], found["metadatas"])]
        return sorted(chunks, key=lambda chunk: chunk.metadata["chunk_id"])

    def search(self, query: str, k: int, where: dict | None) -> list[Document]:
        return self._chroma.similarity_search(query, k=k, filter=where)


def get_store(config: RAGConfig) -> ChunkStore:
    """The process's one store for this index directory.

    Chroma keeps one system per directory and drops it when a client goes away,
    so a client per call would race when tools run in parallel.
    """
    with _stores_lock:
        store = _stores.get(config.persist_dir)
        if store is None:
            store = _stores[config.persist_dir] = ChunkStore(config)
        return store
