"""LangChain chat-model access used by the agent layer."""

from agent.llm.factory import get_chat_model, model_key_name
from agent.llm.openrouter import get_openrouter_chat_model

__all__ = [
    "get_chat_model",
    "get_openrouter_chat_model",
    "model_key_name",
]
