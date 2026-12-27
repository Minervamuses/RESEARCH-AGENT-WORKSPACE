"""One suggested requirement per turn, for when the author says how to write from now on.

The tool stores nothing and asks for no approval. The turn's successful result
carries what it accepted, and only the author's click saves it, through the same
request as an edit in Writing. Removing this module, its tool and the card
leaves the rest of the writing requirements as they are.
"""

from __future__ import annotations

import json

SUGGEST_REQUIREMENT_TOOL = "suggest_writing_requirement"
MAX_SUGGESTION_BYTES = 2_048

SUGGEST_REQUIREMENT_DESCRIPTION = (
    "Offer the author one requirement to keep for the open document. Call it only when the author's "
    "message in this turn says that something applies from now on (「以後例子都放附錄」), alone or together "
    "with a change to make now. Do not call it for something meant for this time or this passage, when "
    "the author does not want it saved, for your own ideas, or because of how the author edits. "
    "requirement: one self-contained sentence close to the author's words. conflicts_with: only if a "
    "saved requirement says the opposite, that line copied verbatim. At most one per turn. It saves "
    "nothing and changes no text; the author decides, so do not say it was saved and do not ask about it."
)


class _WritingSuggestionOps:
    """DesktopService's part of the suggestion card; `self` is the DesktopService."""

    async def _desktop_suggest_requirement(self, requirement: str, conflicts_with: str | None = None) -> str:
        """Keep one suggestion with the running turn, if it can belong to the open document."""

        def refused(issue: str) -> str:
            return json.dumps({"status": "failed", "issue": issue}, ensure_ascii=False)

        turn = self._running_turn
        if turn is None or turn.stopping or turn.writing_action is not None or turn.document_context is None:
            return refused("No document is open in this turn.")
        if turn.writing_suggestion is not None:
            return refused("This turn already has a suggestion; the first one stays.")
        text = " ".join(requirement.split())
        try:
            size = len(text.encode("utf-8"))
        except UnicodeError:
            return refused("The requirement must be valid text.")
        if not text or size > MAX_SUGGESTION_BYTES:
            return refused(f"The requirement must hold 1-{MAX_SUGGESTION_BYTES} UTF-8 bytes.")
        saved = [line.strip() for line in turn.saved_requirements.splitlines()]
        if text in saved:
            return json.dumps({"status": "already saved"})
        suggestion = {"path": turn.document_context["path"], "text": text}
        if conflicts_with is not None and conflicts_with.strip():
            if conflicts_with.strip() not in saved:
                return refused("conflicts_with is not one of the saved requirements. Copy that line verbatim, or leave it out.")
            suggestion["conflictsWith"] = conflicts_with.strip()
        turn.writing_suggestion = suggestion
        return json.dumps({"status": "offered", "saved": False})
