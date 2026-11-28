"""Progress reporting and cancellation, independent of any UI toolkit."""

from __future__ import annotations

import threading
from typing import Callable, Optional

from epub_librarian.core.errors import CancelledError

# progress(done, total, message)
ProgressCallback = Callable[[int, int, str], None]


class CancelToken:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise CancelledError("Opération annulée par l'utilisateur")


def noop_progress(done: int, total: int, message: str) -> None:  # pragma: no cover - trivial
    return None


def safe_progress(cb: Optional[ProgressCallback]) -> ProgressCallback:
    return cb or noop_progress
