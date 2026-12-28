"""Choose the provider of the main chat model from its configured id."""

from langchain_core.language_models import BaseChatModel

from agent.config import AgentConfig
from agent.llm.gemini import get_gemini_chat_model
from agent.llm.keys import GEMINI_MODEL_PREFIX
from agent.llm.openrouter import get_openrouter_chat_model


def model_key_name(config: AgentConfig) -> str:
    """Return the environment variable that holds the main model's API key."""
    return "GEMINI_API_KEY" if config.llm_model.startswith(GEMINI_MODEL_PREFIX) else "OPENROUTER_API_KEY"


def get_chat_model(config: AgentConfig | None = None) -> BaseChatModel:
    """Return the configured main chat model for use with LangGraph.

    ``gemini:<model>`` calls the Gemini API directly; every other id is an
    OpenRouter model. The provider belongs to the id, not to a separate
    setting, because one config can hold models from both.
    """
    config = config or AgentConfig()
    if config.llm_model.startswith(GEMINI_MODEL_PREFIX):
        return get_gemini_chat_model(
            config, model_name=config.llm_model.removeprefix(GEMINI_MODEL_PREFIX),
        )
    return get_openrouter_chat_model(config, max_tokens=config.llm_max_tokens)
