"""Gemini API provider used internally by rag (tagger), plus shared Gemini settings."""

import os

from rag.llm.chat_completions import ChatCompletionsLLM

GEMINI_MODEL_PREFIX = "gemini:"
"""Marks a configured model id as a Gemini API model instead of an OpenRouter one."""

GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


def get_gemini_api_key() -> str:
    """Return the Gemini API key, failing fast when it is missing."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    return api_key


class GeminiLLM(ChatCompletionsLLM):
    """LLM provider via the Gemini API's OpenAI-compatible endpoint."""

    base_url = GEMINI_OPENAI_BASE_URL
    request_defaults = {"reasoning_effort": "low"}

    def __init__(self, model: str):
        super().__init__(model.removeprefix(GEMINI_MODEL_PREFIX), api_key=get_gemini_api_key())
