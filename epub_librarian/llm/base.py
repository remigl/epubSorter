"""Abstract interface for local LLMs. The rest of the code never depends on a specific model."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

# 4096 tokens: what Ollama itself picks for an 8 GB GPU, enough for every prompt of the app.
DEFAULT_CONTEXT = 4096
# Conservative estimate for French / English text with modern tokenizers (fewer chars = safer).
CHARS_PER_TOKEN = 3.0


@dataclass
class LLMOptions:
    temperature: float = 0.1
    context: int = 0  # 0 = automatic (DEFAULT_CONTEXT, constant for the whole session)
    timeout: float = 180.0
    max_output_tokens: int = 450  # the JSON answer is ~150-250 tokens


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

    def context_size(self) -> int:
        """Context window used for EVERY request of the session.

        It must not change from one request to the next: Ollama reloads the whole model on the GPU
        each time ``num_ctx`` changes, which is slow and can exhaust video memory (Vulkan OOM).
        """
        return self.options.context or DEFAULT_CONTEXT

    def prompt_budget_chars(self, system: str | None) -> int:
        """How many characters of user prompt fit in the context, next to the system prompt and the answer."""
        tokens = self.context_size() - self.options.max_output_tokens - 128
        return max(1500, int(tokens * CHARS_PER_TOKEN) - len(system or ""))
