"""Chat model factory: Groq by default, Anthropic and OpenAI as options."""

from __future__ import annotations

from langchain_core.language_models import BaseChatModel

from .config import Provider, Settings


class ProviderNotConfigured(RuntimeError):
    pass


def get_chat_model(provider: Provider, settings: Settings) -> BaseChatModel:
    api_key = settings.api_key_for(provider)
    if not api_key:
        raise ProviderNotConfigured(
            f"No API key for {provider!r}. Set {provider.upper()}_API_KEY in .env."
        )
    model = settings.model_for(provider)
    temperature = settings.llm_temperature

    if provider == "groq":
        from langchain_groq import ChatGroq

        return ChatGroq(model=model, api_key=api_key, temperature=temperature, max_retries=2)
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(model=model, api_key=api_key, temperature=temperature,
                             max_tokens=2048, max_retries=2)
    if provider == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model=model, api_key=api_key, max_retries=2)
    raise ValueError(f"Unknown provider {provider!r}")
