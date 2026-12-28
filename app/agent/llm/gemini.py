"""Gemini API chat-model factory for the agent layer.

Uses the native ``langchain-google-genai`` integration rather than Google's
OpenAI-compatible endpoint: Gemini rejects a multi-step tool turn whose
earlier thought signatures are missing, and the native integration keeps them
on the ``AIMessage``.
"""

import logging

import httpx
from google import genai
from google.genai import types
from langchain_google_genai import ChatGoogleGenerativeAI

from agent.config import AgentConfig
from agent.llm.keys import get_gemini_api_key
from agent.llm.retry import RetryingAsyncClient, RetryingClient

# The integration names every JSON Schema key that Gemini has no use for, for
# every tool, on every request.
logging.getLogger("langchain_google_genai._function_utils").addFilter(
    lambda record: "is not supported in schema, ignoring" not in record.getMessage()
)


def bounded_genai_client(
    config: AgentConfig,
    *,
    transport: httpx.BaseTransport | None = None,
    async_transport: httpx.AsyncBaseTransport | None = None,
) -> genai.Client:
    """Build the SDK client with the project's counted retry policy.

    The SDK's own retry also re-sends timed-out requests, so one stuck call
    could wait ``llm_request_timeout_ms`` several times. The factory turns it
    off and the clients from ``agent.llm.retry`` retry instead. Transports
    exist only for offline tests.
    """
    retries = max(0, config.llm_max_retries)
    return genai.Client(
        api_key=get_gemini_api_key(),
        http_options=types.HttpOptions(
            httpx_client=RetryingClient(
                provider="gemini", max_retries=retries, follow_redirects=True, transport=transport,
            ),
            httpx_async_client=RetryingAsyncClient(
                provider="gemini", max_retries=retries, follow_redirects=True, transport=async_transport,
            ),
        ),
    )


def get_gemini_chat_model(config: AgentConfig, *, model_name: str) -> ChatGoogleGenerativeAI:
    """Return a Gemini API chat model; ``model_name`` has no provider prefix."""
    model = ChatGoogleGenerativeAI(
        model=model_name,
        # Passed explicitly: the integration would prefer GOOGLE_API_KEY.
        google_api_key=get_gemini_api_key(),
        max_tokens=config.llm_max_tokens,
        timeout=config.llm_request_timeout_ms / 1000,
        max_retries=1,  # One attempt in total; 0 would mean the SDK default.
    )
    model.client = bounded_genai_client(config)
    return model
