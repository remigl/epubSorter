"""Abstract interface for local LLMs. The rest of the code never depends on a specific model."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass
class LLMOptions:
    temperature: float = 0.1
    context: int = 0  # 0 = automatic
    timeout: float = 180.0
    max_output_tokens: int = 900


class LocalLLMProvider(ABC):
    """A local language model. ``analyze`` returns the raw text answer (expected to be JSON)."""

    name: str = "abstract"

    def __init__(self, model: str = "", options: LLMOptions | None = None) -> None:
        self.model = model
        self.options = options or LLMOptions()

    @property
    def model_id(self) -> str:
        """Identifier used as a cache key: provider + model."""
        return f"{self.name}:{self.model or 'default'}"

    @abstractmethod
    def analyze(self, prompt: str, *, system: str | None = None, schema: dict[str, Any] | None = None) -> str:
        """Send a prompt and return the raw answer. Raises LLMUnavailableError when unreachable."""

    def is_available(self) -> bool:
        try:
            self.list_models()
            return True
        except Exception:
            return False

    def list_models(self) -> list[str]:
        return [self.model] if self.model else []

    def endpoint(self) -> str | None:
        return None

    @staticmethod
    def auto_context(prompt: str, system: str | None, output_tokens: int) -> int:
        est = int((len(prompt) + len(system or "")) / 3.2) + output_tokens + 256
        for size in (2048, 4096, 8192, 12288, 16384, 32768):
            if est <= size:
                return size
        return 32768
