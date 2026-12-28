"""Token-based sliding-window chunker."""

import tiktoken
from langchain_core.documents import Document

from rag.config import RAGConfig, validate_chunking
from rag.types import check_cancelled


class TokenChunker:
    """Split text using a token-based sliding window.

    Encodes text into tokens using tiktoken, then creates chunks
    of fixed token size with overlap. Format-agnostic — works on
    any text (code, markdown, meeting notes, papers).
    """

    def __init__(self, config: RAGConfig):
        validate_chunking(config.chunk_size, config.chunk_overlap)
        self.config = config
        self.chunk_size = config.chunk_size
        self.chunk_overlap = config.chunk_overlap
        self._enc = tiktoken.get_encoding(config.encoding_model)

    def chunk(self, text: str, pid: str) -> list[Document]:
        """Split text into token-windowed chunks.

        Args:
            text: The full document text to chunk.
            pid: Document identifier for metadata.

        Returns:
            List of Documents with page_content and metadata.
        """
        check_cancelled()
        # A document may quote a model's control tokens; here they are plain text.
        tokens = self._enc.encode(text, disallowed_special=())
        if not tokens:
            return []

        documents: list[Document] = []
        start = 0
        chunk_id = 0

        while start < len(tokens):
            check_cancelled()
            end = min(start + self.chunk_size, len(tokens))
            # A window can cut a character in half; the overlap keeps it whole in the next one.
            chunk_text = self._enc.decode(tokens[start:end]).strip("\ufffd")

            documents.append(Document(
                page_content=chunk_text,
                metadata={
                    "pid": pid,
                    "chunk_id": chunk_id,
                    "token_count": end - start,
                },
            ))

            chunk_id += 1
            if end == len(tokens):
                break
            start += self.chunk_size - self.chunk_overlap

        return documents
