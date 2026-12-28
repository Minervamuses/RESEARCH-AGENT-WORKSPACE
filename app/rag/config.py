"""Central configuration for the RAG library.

Only settings rag itself needs belong here. Hosts layer their own config on
top via subclassing.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path


def validate_chunking(chunk_size: object, chunk_overlap: object) -> None:
    """Reject chunk windows that cannot advance safely."""
    if type(chunk_size) is not int or chunk_size <= 0:
        raise ValueError("chunk_size must be a positive integer")
    if (
        type(chunk_overlap) is not int
        or chunk_overlap < 0
        or chunk_overlap >= chunk_size
    ):
        raise ValueError(
            "chunk_overlap must be an integer satisfying "
            "0 <= chunk_overlap < chunk_size"
        )


def _default_persist_dir() -> str:
    """Where a library caller's index goes: ``KMS_STORE_DIR``, or ``store/`` in the app folder.

    The app itself always names a directory: one index per project.
    """
    env = os.environ.get("KMS_STORE_DIR")
    if env:
        return env
    app_root = Path(__file__).resolve().parent.parent
    return str(app_root / "store")


@dataclass
class RAGConfig:
    """Configuration for rag storage, chunking, embedding, and retrieval.

    Subclassing is the supported extension pattern for host-specific settings;
    keep fields in this base class limited to values rag itself consumes.
    """

    # Storage
    persist_dir: str = field(default_factory=_default_persist_dir)
    """Directory of one index: Chroma's files and `index.json`. It can be rebuilt."""

    # Chunking
    chunk_size: int = 1200
    """Maximum token count per chunk produced during ingest."""
    chunk_overlap: int = 100
    """Number of tokens repeated between adjacent chunks during ingest."""
    encoding_model: str = "o200k_base"
    """Tiktoken encoding name used by the token chunker."""

    # Embedding
    embed_model: str = "bge-m3"
    """Ollama embedding model name used for ingest and semantic search."""

    def __post_init__(self) -> None:
        validate_chunking(self.chunk_size, self.chunk_overlap)

    def record_path(self) -> Path:
        """What the index holds: file versions and folder summaries."""
        return Path(self.persist_dir) / "index.json"
