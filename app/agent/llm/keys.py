"""API keys and addresses of the model providers."""

import os

GEMINI_MODEL_PREFIX = "gemini:"
"""Marks a configured model id as a Gemini API model instead of an OpenRouter one."""

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


def _required(name: str) -> str:
    key = os.getenv(name)
    if not key:
        raise RuntimeError(f"{name} is not set")
    return key


def get_gemini_api_key() -> str:
    return _required("GEMINI_API_KEY")


def get_openrouter_api_key() -> str:
    return _required("OPENROUTER_API_KEY")
