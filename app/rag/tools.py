"""Framework-neutral tool schemas and dispatch for agent integrations."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any, Callable

from rag.api import explore, get_context, search
from rag.config import RAGConfig


DATE_DESCRIPTION = (
    "YYYY-MM-DD, compared with a YYYYMMDD folder in the file's path."
)

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "rag_search",
        "description": (
            "Search the project's index by meaning and return the closest "
            "passages. The filters are optional and combine."
        ),
        "input_schema": {
            "$schema": "http://json-schema.org/draft-07/schema#",
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "What to look for, in natural language."
                    ),
                },
                "k": {
                    "type": "integer",
                    "default": 5,
                    "minimum": 1,
                    "description": "Maximum number of final hits to return.",
                },
                "folder_prefix": {
                    "type": "string",
                    "description": (
                        "Only folders whose path starts with this."
                    ),
                },
                "category": {
                    "type": "string",
                    "description": "Only folders with this category, as listed by rag_explore.",
                },
                "file_type": {
                    "type": "string",
                    "description": "Only this file extension, such as .md or .tex.",
                },
                "date_from": {
                    "type": "string",
                    "pattern": "^\\d{4}-\\d{2}-\\d{2}$",
                    "description": f"Inclusive lower bound. {DATE_DESCRIPTION}",
                },
                "date_to": {
                    "type": "string",
                    "pattern": "^\\d{4}-\\d{2}-\\d{2}$",
                    "description": f"Inclusive upper bound. {DATE_DESCRIPTION}",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "rag_explore",
        "description": (
            "List what the project's index contains: its folders with tags and "
            "summaries, all categories and tags, and the date range."
        ),
        "input_schema": {
            "$schema": "http://json-schema.org/draft-07/schema#",
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "category": {
                    "type": "string",
                    "description": (
                        "List only the folders of this category."
                    ),
                },
            },
        },
    },
    {
        "name": "rag_get_context",
        "description": (
            "Return one passage from rag_search with the passages around it in "
            "the same file."
        ),
        "input_schema": {
            "$schema": "http://json-schema.org/draft-07/schema#",
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "pid": {
                    "type": "string",
                    "description": "The pid of a search result.",
                },
                "chunk_id": {
                    "type": "integer",
                    "description": "The chunk_id of that result.",
                },
                "window": {
                    "type": "integer",
                    "default": 1,
                    "description": (
                        "How many passages to add before and after, 0 to 3."
                    ),
                },
            },
            "required": ["pid", "chunk_id"],
        },
    },
]

_CALLS: dict[str, Callable[..., Any]] = {
    "rag_search": search,
    "rag_explore": explore,
    "rag_get_context": get_context,
}


def _to_wire(value: Any) -> Any:
    """Convert public dataclass returns into framework-neutral containers."""
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, list):
        return [_to_wire(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_to_wire(item) for item in value)
    if isinstance(value, dict):
        return {key: _to_wire(item) for key, item in value.items()}
    return value


def dispatch(
    name: str,
    args: dict,
    *,
    config: RAGConfig | None = None,
) -> Any:
    """Call a rag tool by name and serialize dataclass returns.

    `config` is injected by trusted host code and is intentionally not part of
    any tool input schema.
    """
    if name not in _CALLS:
        available = ", ".join(sorted(_CALLS))
        raise ValueError(f"Unknown rag tool {name!r}. Available tools: {available}")
    if not isinstance(args, dict):
        raise TypeError("args must be a dict")
    if "config" in args:
        raise ValueError("config must be passed as dispatch(..., config=...), not in args")

    call_args = dict(args)
    if config is not None:
        call_args["config"] = config

    return _to_wire(_CALLS[name](**call_args))
