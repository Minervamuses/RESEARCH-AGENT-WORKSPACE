"""Framework-neutral retrieval over one index per project.

Reading and tool schemas load at once; Chroma, Ollama and the tokenizer load on
first use.
"""

from rag.api import explore, get_context, search
from rag.config import RAGConfig
from rag.index import IndexPlan, IndexResult, apply_index, has_index, plan_index
from rag.tools import TOOL_SCHEMAS, dispatch
from rag.types import ContextChunk, ContextWindow, FolderSummary, Hit, Inventory

__all__ = [
    "ContextChunk", "ContextWindow", "FolderSummary", "Hit", "IndexPlan", "IndexResult", "Inventory",
    "RAGConfig", "TOOL_SCHEMAS", "apply_index", "dispatch", "explore", "get_context", "has_index",
    "plan_index", "search",
]
