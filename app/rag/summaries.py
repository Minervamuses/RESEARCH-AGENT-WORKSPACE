"""Tags and a short summary for one folder, written by a model the host supplies."""

from __future__ import annotations

import json
from collections.abc import Callable

PROMPT_TEMPLATE = """You are a research project classifier. Given a folder path and its contents, return a JSON object with:
1. "tags": 2-4 hierarchical tags from broad to specific (lowercase kebab-case)
2. "summary": a 1-2 sentence natural language summary of what this folder contains

Rules for tags:
- First tag: broad category (e.g. "source-code", "research-notes", "documentation", "config", "legacy-code", "web-frontend", "web-backend", "data", "tests")
- Following tags: increasingly specific topic (e.g. "scoring", "mutation", "etl", "deployment", "debugging")

Rules for summary:
- Describe the PURPOSE and CONTENT of the folder
- Mention key topics, algorithms, or systems discussed
- Be specific enough that someone could decide if this folder is relevant to their question

Return ONLY a JSON object, no explanation.

Folder: {folder_path}
Files: {file_list}
Previews:
{previews}

JSON:"""


def first_line(text: str) -> str:
    return next((line.strip()[:120] for line in text.splitlines() if line.strip()), "")


def summarize_folder(folder: str, texts: dict[str, str], complete: Callable[[str], str]) -> dict:
    """Return ``{"tags": [...], "summary": str}``; *texts* maps file names to their text.

    The model sees at most 20 file names and the first line of ten files. An
    unreadable reply falls back to the folder's own name.
    """
    names = list(texts)
    reply = complete(PROMPT_TEMPLATE.format(
        folder_path=folder or "(project root)",
        file_list=", ".join(names[:20]),
        previews="\n".join(f"  {name}: {first_line(texts[name])}" for name in names[:10]),
    ))
    try:
        data = json.loads(reply[reply.index("{"):reply.rindex("}") + 1])
        tags, summary = data.get("tags"), data.get("summary")
        if isinstance(tags, list) and tags and all(isinstance(tag, str) for tag in tags) and isinstance(summary, str):
            return {"tags": tags, "summary": summary}
    except (ValueError, AttributeError):
        pass
    label = folder or "project root"
    return {"tags": [label.split("/")[0].lower().replace(" ", "-")], "summary": f"Contents of {label}"}
