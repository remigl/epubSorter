from __future__ import annotations

from typing import Any

from epub_librarian.core.errors import LLMResponseError
from epub_librarian.llm.base import LLMOptions, LocalLLMProvider
from epub_librarian.llm.guard import HTTPStatusError, http_json

DEFAULT_URL = "http://127.0.0.1:11434"


class OllamaProvider(LocalLLMProvider):
    """Ollama (https://ollama.com) — /api/chat with structured outputs (JSON schema)."""

    name = "ollama"

    def __init__(
        self, model: str = "", options: LLMOptions | None = None, base_url: str = "", allow_lan: bool = False
    ):
        super().__init__(model, options)
        self.base_url = (base_url or DEFAULT_URL).rstrip("/")
        self.allow_lan = allow_lan
        self._schema_supported = True

    def endpoint(self) -> str:
        return self.base_url

    def list_models(self) -> list[str]:
        data = http_json(f"{self.base_url}/api/tags", timeout=10, allow_lan=self.allow_lan)
        return sorted(m.get("name", "") for m in data.get("models", []) if m.get("name"))

    def analyze(self, prompt: str, *, system: str | None = None, schema: dict[str, Any] | None = None) -> str:
        if not self.model:
            models = self.list_models()
            if not models:
                raise LLMResponseError("Aucun modèle installé dans Ollama (ollama pull <modèle>)")
            self.model = models[0]
        messages = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": prompt}
        ]
        ctx = self.options.context or self.auto_context(prompt, system, self.options.max_output_tokens)
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": self.options.temperature,
                "num_ctx": ctx,
                "num_predict": self.options.max_output_tokens,
            },
        }
        if schema is not None:
            payload["format"] = schema if self._schema_supported else "json"
        try:
            data = http_json(
                f"{self.base_url}/api/chat", payload, timeout=self.options.timeout, allow_lan=self.allow_lan
            )
        except HTTPStatusError as e:
            if schema is not None and self._schema_supported and e.status in (400, 422, 500):
                # Old Ollama versions only accept format="json".
                self._schema_supported = False
                payload["format"] = "json"
                data = http_json(
                    f"{self.base_url}/api/chat",
                    payload,
                    timeout=self.options.timeout,
                    allow_lan=self.allow_lan,
                )
            else:
                raise
        content = (data.get("message") or {}).get("content")
        if not isinstance(content, str):
            raise LLMResponseError("Réponse Ollama inattendue (pas de message.content)")
        return content
