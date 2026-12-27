"""OpenRouter chat-model factory for the agent layer.

Built on the dedicated ``langchain-openrouter`` integration (pinned; the
package is still marked beta) instead of ``ChatOpenAI``: it understands
OpenRouter's tool calling, reasoning, and provider metadata natively, so
finish_reason/native_finish_reason and usage reach ``response_metadata``
for turn observability. The rag package keeps its own factory; only the
agent layer migrates here.
"""

import httpx
import openrouter
from langchain_openrouter import ChatOpenRouter
from rag import OPENROUTER_BASE_URL, get_openrouter_api_key

from agent.config import AgentConfig
from agent.llm.retry import RetryingAsyncClient, RetryingClient


def bounded_sdk_client(
    model: ChatOpenRouter,
    config: AgentConfig,
    *,
    transport: httpx.BaseTransport | None = None,
    async_transport: httpx.AsyncBaseTransport | None = None,
) -> openrouter.OpenRouter:
    """Build the SDK client with a finite HTTP timeout and a counted retry policy.

    ``ChatOpenRouter`` maps ``max_retries=N`` to an N x 150 s SDK backoff
    window (``0`` falls back to the SDK's 60-minute default) and leaves the
    HTTP timeout unset, so the factory supplies its own client. SDK retries
    are disabled; the clients from ``agent.llm.retry`` retry instead.
    Attribution headers match the integration's. Transports exist only for
    offline tests.
    """
    headers: dict[str, str] = {}
    if model.app_url:
        headers["HTTP-Referer"] = model.app_url
    if model.app_title:
        headers["X-Title"] = model.app_title
    if model.app_categories:
        headers["X-OpenRouter-Categories"] = ",".join(model.app_categories)
    retries = max(0, config.llm_max_retries)
    return openrouter.OpenRouter(
        api_key=model.openrouter_api_key.get_secret_value(),
        server_url=model.openrouter_api_base,
        client=RetryingClient(
            provider="openrouter", max_retries=retries, headers=headers, follow_redirects=True, transport=transport,
        ),
        async_client=RetryingAsyncClient(
            provider="openrouter", max_retries=retries, headers=headers, follow_redirects=True, transport=async_transport,
        ),
        retry_config=None,  # Explicit None disables SDK retries; UNSET would not.
        timeout_ms=config.llm_request_timeout_ms,
    )


def get_openrouter_chat_model(
    config: AgentConfig | None = None,
    *,
    model_name: str | None = None,
    max_tokens: int | None = None,
    temperature: float | None = None,
) -> ChatOpenRouter:
    """Return an OpenRouter-backed LangChain chat model.

    Core runtime and one-off prompt-to-text helpers share this factory so the
    agent has one model access contract.
    """
    config = config or AgentConfig()
    kwargs: dict[str, object] = {
        "base_url": OPENROUTER_BASE_URL,
        "api_key": get_openrouter_api_key(),
        "model": model_name or config.llm_model,
        "max_retries": config.llm_max_retries,
        "timeout": config.llm_request_timeout_ms,
    }
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    if temperature is not None:
        kwargs["temperature"] = temperature
    model = ChatOpenRouter(**kwargs)
    model.client = bounded_sdk_client(model, config)
    return model
