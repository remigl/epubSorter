from __future__ import annotations

from typing import Any

from epub_librarian.core.errors import LLMResponseError
from epub_librarian.llm.base import LLMOptions, LocalLLMProvider
from epub_librarian.llm.guard import HTTPStatusError, http_json


class OpenAICompatibleProvider(LocalLLMProvider):
    """Local servers exposing the OpenAI-compatible API (/v1/chat/completions).

    Used for llama.cpp (``llama-server``) and LM Studio. Nothing is sent to OpenAI: the URL is
    checked by the privacy guard and must point to this machine.
    """

    name = "openai-compatible"
    default_url = "http://127.0.0.1:8080"

    def __init__(
        self,
        model: str = "",
        options: LLMOptions | None = None,
        base_url: str = "",
        allow_lan: bool = False,
        structured: str = "schema",
    ):
        super().__init__(model, options)
        self.base_url = (base_url or self.default_url).rstrip("/")
        if self.base_url.endswith("/v1"):
            self.base_url = self.base_url[:-3]
        self.allow_lan = allow_lan
        self.structured = structured

    @property
    def structured(self) -> str:
        return {"json_schema": "schema", "json_object": "json", "none": "off"}[self._format_mode]

    @structured.setter
    def structured(self, value: str) -> None:
        # "schema" -> json_schema, "json" -> json_object, "off" -> no response_format
        self._format_mode = {"schema": "json_schema", "json": "json_object", "off": "none"}.get(
            value, "json_schema"
        )

    def endpoint(self) -> str:
        return self.base_url

    def list_models(self) -> list[str]:
        data = http_json(f"{self.base_url}/v1/models", timeout=10, allow_lan=self.allow_lan)
        return sorted(m.get("id", "") for m in data.get("data", []) if m.get("id"))

    def _response_format(self, schema: dict[str, Any] | None) -> dict[str, Any] | None:
        if schema is None or self._format_mode == "none":
            return None
        if self._format_mode == "json_object":
            return {"type": "json_object"}
        return {
            "type": "json_schema",
            "json_schema": {"name": "book_analysis", "strict": True, "schema": schema},
        }

    def analyze(self, prompt: str, *, system: str | None = None, schema: dict[str, Any] | None = None) -> str:
        messages = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": prompt}
        ]
        payload: dict[str, Any] = {
            "model": self.model or "local-model",
            "messages": messages,
            "temperature": self.options.temperature,
            "max_tokens": self.options.max_output_tokens,
            "stream": False,
        }
        while True:
            rf = self._response_format(schema)
            if rf:
                payload["response_format"] = rf
            else:
                payload.pop("response_format", None)
            try:
                data = http_json(
                    f"{self.base_url}/v1/chat/completions",
                    payload,
                    timeout=self.options.timeout,
                    allow_lan=self.allow_lan,
                )
                break
            except HTTPStatusError as e:
                if rf is not None and e.status in (400, 422, 500, 501):
                    self._format_mode = "json_object" if self._format_mode == "json_schema" else "none"
                    continue
                raise
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise LLMResponseError("Réponse inattendue du serveur (choices[0].message.content absent)") from e
        if not isinstance(content, str):
            raise LLMResponseError("Contenu de réponse vide")
        return content


class LlamaCppProvider(OpenAICompatibleProvider):
    name = "llamacpp"
    default_url = "http://127.0.0.1:8080"


class LMStudioProvider(OpenAICompatibleProvider):
    name = "lmstudio"
    default_url = "http://127.0.0.1:1234"
