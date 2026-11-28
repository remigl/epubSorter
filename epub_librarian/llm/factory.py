from __future__ import annotations

from epub_librarian.config.settings import LLMSettings
from epub_librarian.llm.base import LLMOptions, LocalLLMProvider
from epub_librarian.llm.guard import classify_host
from epub_librarian.llm.ollama import OllamaProvider
from epub_librarian.llm.openai_compat import LlamaCppProvider, LMStudioProvider

PROVIDERS = {
    "ollama": ("Ollama", OllamaProvider),
    "llamacpp": ("llama.cpp (llama-server)", LlamaCppProvider),
    "lmstudio": ("LM Studio", LMStudioProvider),
}


def create_provider(settings: LLMSettings) -> LocalLLMProvider | None:
    """Return the configured provider, or None when the LLM is disabled ("none")."""
    if settings.provider in ("", "none", "off"):
        return None
    entry = PROVIDERS.get(settings.provider)
    if entry is None:
        raise ValueError(f"Fournisseur LLM inconnu : {settings.provider}")
    opts = LLMOptions(temperature=settings.temperature, context=settings.context, timeout=settings.timeout)
    return entry[1](
        model=settings.model,
        options=opts,
        base_url=settings.base_url,
        allow_lan=settings.allow_lan,
        structured=settings.structured_output,
    )


def privacy_status(provider: LocalLLMProvider | None) -> str:
    """ "local" (loopback or no LLM), "lan" (explicitly allowed), "remote" (refused anyway)."""
    if provider is None or provider.endpoint() is None:
        return "local"
    kind = classify_host(provider.endpoint() or "")
    return {"loopback": "local"}.get(kind, kind)
