"""The form a submitted context has outside memory: every long text once.

In memory each document snapshot carries its full text, so a turn can be read
without looking anything up. On the wire and in a conversation file a snapshot
holds ``textRef`` instead, an index into a ``texts`` list with each different
text once. ``desktop/src/lib/packing.ts`` is the same code for the app; both
are tested with ``desktop/protocol/v1/packed_context.json``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from agent.conversations.models import ConversationValidationError


class TextTable:
    """The ``texts`` list while it is being built."""

    def __init__(self) -> None:
        self.texts: list[str] = []
        self._index: dict[str, int] = {}

    def ref(self, text: str) -> int:
        """Return the index of *text*, which is added when it is new."""
        if text not in self._index:
            self._index[text] = len(self.texts)
            self.texts.append(text)
        return self._index[text]


def _with_text_holders(
    context: dict[str, Any], change: Callable[[dict[str, Any], str], dict[str, Any]],
) -> dict[str, Any]:
    """A copy in which *change* rewrote every part that holds a long text."""
    result = {**context, "projectRules": change(context["projectRules"], "text")}
    if "documentContext" in context:
        result["documentContext"] = change(context["documentContext"], "sourceText")
    result["references"] = [
        {**item, "document": {
            **item["document"], "snapshot": change(item["document"]["snapshot"], "sourceText"),
        }} if "document" in item else item
        for item in context["references"]
    ]
    return result


def pack_into(context: dict[str, Any], table: TextTable) -> dict[str, Any]:
    """*context* with its long texts moved into a table that other turns may share."""
    def pack(part: dict[str, Any], key: str) -> dict[str, Any]:
        return {**{name: value for name, value in part.items() if name != key}, "textRef": table.ref(part[key])}
    return _with_text_holders(context, pack)


def unpack_from(context: dict[str, Any], texts: list[str]) -> dict[str, Any]:
    """The inverse of :func:`pack_into`."""
    def unpack(part: dict[str, Any], key: str) -> dict[str, Any]:
        return {**{name: value for name, value in part.items() if name != "textRef"}, key: text_at(texts, part["textRef"])}
    try:
        return _with_text_holders(context, unpack)
    except (KeyError, TypeError) as exc:
        raise ConversationValidationError("submittedContext has missing or unexpected fields") from exc


def text_at(texts: list[str], index: object) -> str:
    if type(index) is not int or not 0 <= index < len(texts):
        raise ConversationValidationError("a textRef points outside its texts")
    return texts[index]


def pack_context(context: dict[str, Any]) -> dict[str, Any]:
    """One submitted context as the wire carries it, with its own ``texts``."""
    table = TextTable()
    packed = pack_into(context, table)
    return {**packed, "texts": table.texts}


def unpack_context(packed: dict[str, Any]) -> dict[str, Any]:
    """The inverse of :func:`pack_context`."""
    return unpack_from({key: value for key, value in packed.items() if key != "texts"}, packed["texts"])


# A shorter document is not worth an entry of its own in the prompt.
_MIN_SHARED_CHARS = 256


def _as_quoted(text: str) -> str:
    """*text* as it stands inside a prompt, which quotes its sources as JSON."""
    return json.dumps(text, ensure_ascii=False)[1:-1]


def pack_prompt(prompt: str, context: dict[str, Any], table: TextTable) -> str | list[str | int]:
    """*prompt* with every full copy of a document in *context* replaced by its index.

    The result is the prompt itself, or its pieces in order; a number stands for
    that text as JSON quotes it. Joining the pieces gives back the same characters.
    """
    snapshots = [context.get("documentContext"), *(
        item["document"]["snapshot"] for item in context["references"] if "document" in item
    )]
    sources = {snapshot["sourceText"] for snapshot in snapshots if snapshot is not None}
    pieces: list[str | int] = [prompt]
    for text in sorted(sources, key=len, reverse=True):
        if len(text) < _MIN_SHARED_CHARS:
            break
        quoted, split = _as_quoted(text), []
        for piece in pieces:
            if isinstance(piece, int) or quoted not in piece:
                split.append(piece)
                continue
            for index, rest in enumerate(piece.split(quoted)):
                split.extend(([table.ref(text)] if index else []) + ([rest] if rest else []))
        pieces = split
    return prompt if pieces == [prompt] else pieces


def unpack_prompt(prompt: object, texts: list[str]) -> object:
    """The inverse of :func:`pack_prompt`; anything but a list is returned as it is."""
    if type(prompt) is not list:
        return prompt
    return "".join(piece if type(piece) is str else _as_quoted(text_at(texts, piece)) for piece in prompt)
