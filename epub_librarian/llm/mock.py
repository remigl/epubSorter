"""Test / offline providers."""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable

from epub_librarian.core.errors import LLMUnavailableError
from epub_librarian.llm.base import LLMOptions, LocalLLMProvider


class MockProvider(LocalLLMProvider):
    """Deterministic provider: ``responder(prompt) -> str | dict``. Records every call."""

    name = "mock"

    def __init__(
        self,
        responder: Callable[[str], Any] | None = None,
        model: str = "mock-model",
        delay: float = 0.0,
        options: LLMOptions | None = None,
    ) -> None:
        super().__init__(model, options)
        self.responder = responder or (
            lambda prompt: {"type": "unknown", "confidence": 0.1, "reason": "mock"}
        )
        self.delay = delay
        self.calls: list[str] = []
        self._lock = threading.Lock()

    def analyze(self, prompt: str, *, system: str | None = None, schema: dict[str, Any] | None = None) -> str:
        with self._lock:
            self.calls.append(prompt)
        if self.delay:
            if self.delay > self.options.timeout:
                time.sleep(min(self.options.timeout, 0.05))
                raise LLMUnavailableError("Délai dépassé (modèle trop lent)")
            time.sleep(self.delay)
        out = self.responder(prompt)
        return out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)

    def list_models(self) -> list[str]:
        return [self.model]


class UnavailableProvider(LocalLLMProvider):
    """Simulates a server that is down."""

    name = "unavailable"

    def __init__(self) -> None:
        super().__init__("none")
        self.calls = 0

    def analyze(self, prompt: str, *, system: str | None = None, schema: dict[str, Any] | None = None) -> str:
        self.calls += 1
        raise LLMUnavailableError("Connexion refusée (simulation)")

    def list_models(self) -> list[str]:
        raise LLMUnavailableError("Connexion refusée (simulation)")
