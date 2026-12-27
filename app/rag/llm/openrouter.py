"""OpenRouter LLM provider used internally by rag (tagger)."""

import os

from rag.llm.chat_completions import ChatCompletionsLLM

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


def get_openrouter_api_key() -> str:
    """Return the OpenRouter API key, failing fast when it is missing."""
    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY is not set")
    return api_key


class OpenRouterLLM(ChatCompletionsLLM):
    """LLM provider via OpenRouter API."""

    base_url = OPENROUTER_BASE_URL

    def __init__(self, model: str):
        super().__init__(model, api_key=get_openrouter_api_key())
