"""The writing guidance every turn carries, read from the built-in writing skill.

``skills/research-writting/SKILL.md`` marks one self-contained passage as shared.
That passage is the single source for the per-turn writing rules; the rest of
the skill and its topic files reach the model only when the skill is selected.
The built-in file is read directly, so a same-named extension or a custom
skills directory cannot put its own text into ordinary turns.
"""

from __future__ import annotations

from functools import lru_cache

from agent.skills.metadata import DEFAULT_SKILLS_DIR

WRITING_SKILL_NAME = "research-writting"
_START = "<!-- shared-guidance:start -->"
_END = "<!-- shared-guidance:end -->"
_ALREADY_SHOWN = (
    '(The shared writing guidance under "Writing rules (every turn)" in the system '
    "message is part of this skill and applies here.)"
)


@lru_cache(maxsize=1)
def shared_writing_guidance() -> str:
    """The marked passage of the built-in writing skill, without its markers."""
    path = DEFAULT_SKILLS_DIR / WRITING_SKILL_NAME / "SKILL.md"
    text = path.read_text(encoding="utf-8")
    before, start, rest = text.partition(_START)
    guidance, end, _after = rest.partition(_END)
    if not (start and end and guidance.strip()):
        raise RuntimeError(f"the built-in writing skill has no shared guidance section: {path}")
    return guidance.strip()


def without_repeated_guidance(skill_context: str, system_prompt: str) -> str:
    """Drop the shared passage from a selected skill when the system prompt has it."""
    guidance = shared_writing_guidance()
    if guidance not in system_prompt:
        return skill_context
    return skill_context.replace(f"{_START}\n{guidance}\n{_END}", _ALREADY_SHOWN)
