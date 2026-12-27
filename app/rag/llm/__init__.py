"""LLM providers used internally by rag (e.g. tagger) and shared provider settings.

Chat-model factories for the agent layer live in ``agent.llm``; the shared
settings (``OPENROUTER_BASE_URL``, ``get_openrouter_api_key``,
``GEMINI_MODEL_PREFIX`` and ``get_gemini_api_key``) are re-exported at the
top-level ``rag`` package.
"""

from rag.llm.chat_completions import ChatCompletionsLLM
from rag.llm.gemini import GEMINI_MODEL_PREFIX, GeminiLLM
from rag.llm.openrouter import OpenRouterLLM


def get_llm(model: str) -> ChatCompletionsLLM:
    """Return the provider for a configured model id (``gemini:`` or OpenRouter)."""
    if model.startswith(GEMINI_MODEL_PREFIX):
        return GeminiLLM(model)
    return OpenRouterLLM(model)


__all__ = ["ChatCompletionsLLM", "GeminiLLM", "OpenRouterLLM", "get_llm"]
