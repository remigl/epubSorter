from __future__ import annotations

import time
from typing import Any

from epub_librarian.core.errors import LLMResponseError
from epub_librarian.core.logging_setup import get_logger
from epub_librarian.llm.base import LLMOptions, LocalLLMProvider
from epub_librarian.llm.guard import HTTPStatusError, http_json

DEFAULT_URL = "http://127.0.0.1:11434"
log = get_logger("llm.ollama")

# Words in an Ollama error that point to the structured-output grammar rather than to the GPU.
_FORMAT_HINTS = ("format", "schema", "grammar")


class OllamaProvider(LocalLLMProvider):
    """Ollama (https://ollama.com) — /api/chat with structured outputs (JSON schema).

    ``structured``: "schema" (strict JSON schema), "json" (any JSON object) or "off".
    A crashed model runner (HTTP 500, "connection forcibly closed"...) is retried: Ollama restarts
    the runner on the next request.
    """

    name = "ollama"
    crash_retries = 2
    retry_delays = (2.0, 6.0)

    def __init__(
        self,
        model: str = "",
        options: LLMOptions | None = None,
        base_url: str = "",
        allow_lan: bool = False,
        structured: str = "schema",
    ):
        super().__init__(model, options)
        self.base_url = (base_url or DEFAULT_URL).rstrip("/")
        self.allow_lan = allow_lan
        self.structured = structured if structured in ("schema", "json", "off") else "schema"

    def endpoint(self) -> str:
        return self.base_url

    def version(self) -> str | None:
        data = http_json(f"{self.base_url}/api/version", timeout=10, allow_lan=self.allow_lan)
        return data.get("version")

    def list_models(self) -> list[str]:
        data = http_json(f"{self.base_url}/api/tags", timeout=10, allow_lan=self.allow_lan)
        return sorted(m.get("name", "") for m in data.get("models", []) if m.get("name"))

    def _format(self, schema: dict[str, Any] | None) -> Any:
        if schema is None or self.structured == "off":
            return None
        return schema if self.structured == "schema" else "json"

    def analyze(self, prompt: str, *, system: str | None = None, schema: dict[str, Any] | None = None) -> str:
        if not self.model:
            models = self.list_models()
            if not models:
                raise LLMResponseError("Aucun modèle installé dans Ollama (ollama pull <modèle>)")
            self.model = models[0]
        messages = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": prompt}
        ]
        ctx = self.context_size()  # constant: a different num_ctx would reload the model on the GPU
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "keep_alive": "15m",  # keep the model on the GPU between books
            "options": {
                "temperature": self.options.temperature,
                "num_ctx": ctx,
                "num_predict": self.options.max_output_tokens,
            },
        }
        fmt = self._format(schema)
        if fmt is not None:
            payload["format"] = fmt
        crashes = 0
        while True:
            try:
                data = http_json(
                    f"{self.base_url}/api/chat",
                    payload,
                    timeout=self.options.timeout,
                    allow_lan=self.allow_lan,
                )
                break
            except HTTPStatusError as e:
                detail = e.detail.lower()
                schema_problem = e.status in (400, 422) or any(h in detail for h in _FORMAT_HINTS)
                if isinstance(payload.get("format"), dict) and schema_problem:
                    # This Ollama / model does not accept the JSON schema: plain JSON mode instead.
                    log.warning("Ollama rejected the JSON schema (%s): falling back to format=json", e)
                    self.structured = "json"
                    payload["format"] = "json"
                    continue
                if e.status >= 500 and crashes < self.crash_retries:
                    # The model runner crashed (GPU driver, VRAM...). Ollama restarts it on the next call.
                    delay = self.retry_delays[min(crashes, len(self.retry_delays) - 1)]
                    crashes += 1
                    log.warning("Ollama runner error (%s): retry %d in %.0fs", e.detail[:200], crashes, delay)
                    time.sleep(delay)
                    continue
                raise
        content = (data.get("message") or {}).get("content")
        if not isinstance(content, str):
            raise LLMResponseError("Réponse Ollama inattendue (pas de message.content)")
        return content
