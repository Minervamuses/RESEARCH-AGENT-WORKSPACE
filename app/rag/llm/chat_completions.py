"""Shared client for the OpenAI-compatible providers rag calls (tagger)."""

from typing import Any

import httpx
from openai import AsyncOpenAI, OpenAI

from rag.types import invoke_provider


class ChatCompletionsLLM:
    """Simple prompt→text calls to one OpenAI-compatible endpoint. Used by LLMTagger."""

    MAX_RETRIES = 3
    # Tag replies are short. The SDK also retries timeouts, so its 600 s default
    # could hold one folder for well over an hour.
    TIMEOUT = httpx.Timeout(120.0, connect=10.0)
    base_url: str
    request_defaults: dict[str, Any] = {}
    """Provider-specific request fields sent with every call."""

    def __init__(self, model: str, *, api_key: str):
        # Delegate 429, connection-error, and 5xx retries to one SDK policy.
        self.client = OpenAI(
            base_url=self.base_url,
            api_key=api_key,
            max_retries=self.MAX_RETRIES,
            timeout=self.TIMEOUT,
        )
        self.model = model

    def invoke(
        self,
        prompt: str,
        max_tokens: int = 256,
        temperature: float | None = None,
        response_format: dict[str, Any] | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> str:
        """Send a prompt to the LLM and return the response."""
        kwargs: dict = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            **self.request_defaults,
        }
        if temperature is not None:
            kwargs["temperature"] = temperature
        if response_format is not None:
            kwargs["response_format"] = response_format
        if extra_body is not None:
            kwargs["extra_body"] = extra_body

        async def request():
            # Each scoped request closes its own async transport on cancellation.
            async with AsyncOpenAI(
                base_url=self.base_url, api_key=self.client.api_key,
                max_retries=self.client.max_retries, timeout=self.client.timeout,
            ) as client:
                return await client.chat.completions.create(**kwargs)

        resp = invoke_provider(
            lambda: self.client.chat.completions.create(**kwargs), request,
        )
        content = resp.choices[0].message.content
        return content.strip() if content else ""
