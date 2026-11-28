"""Background tasks: the UI never freezes, every long task can be cancelled."""

from __future__ import annotations

import logging
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QThread, Signal, Slot

from epub_librarian.core.errors import CancelledError
from epub_librarian.core.events import CancelToken


class Worker(QObject):
    progress = Signal(int, int, str)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.token = CancelToken()

    @Slot()
    def run(self) -> None:
        try:
            result = self.fn(*self.args, progress=self._progress, cancel=self.token, **self.kwargs)
        except CancelledError:
            self.cancelled.emit()
        except Exception as e:  # reported to the user, never crashes the app
            logging.getLogger("epub_librarian.gui").error("Task failed: %s\n%s", e, traceback.format_exc())
            self.failed.emit(str(e))
        else:
            self.finished.emit(result)

    def _progress(self, done: int, total: int, message: str) -> None:
        self.progress.emit(done, total, message)


class TaskRunner(QObject):
    """Runs one task at a time in a QThread.

    Worker signals are connected to *slots of this object*, which lives in the GUI thread, so the
    callbacks always run in the GUI thread (queued connections) — even when they are lambdas.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.thread: QThread | None = None
        self.worker: Worker | None = None
        self._callbacks: dict[str, Callable[..., None]] = {}

    @property
    def busy(self) -> bool:
        return self.thread is not None

    def start(
        self,
        fn: Callable[..., Any],
        *args: Any,
        on_done: Callable[[Any], None],
        on_error: Callable[[str], None],
        on_progress: Callable[[int, int, str], None],
        on_cancel: Callable[[], None],
        **kwargs: Any,
    ) -> Worker:
        assert self.thread is None, "a task is already running"
        self._callbacks = {"done": on_done, "error": on_error, "progress": on_progress, "cancel": on_cancel}
        thread = QThread()
        worker = Worker(fn, *args, **kwargs)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_progress)
        worker.finished.connect(self._on_done)
        worker.failed.connect(self._on_error)
        worker.cancelled.connect(self._on_cancel)
        for sig in (worker.finished, worker.failed, worker.cancelled):
            sig.connect(thread.quit)
        # Cleanup happens in _finish (not on thread.finished): a callback may already have started
        # the next task, which a late cleanup would otherwise destroy.
        self.thread, self.worker = thread, worker
        thread.start()
        return worker

    @Slot(int, int, str)
    def _on_progress(self, done: int, total: int, message: str) -> None:
        self._callbacks["progress"](done, total, message)

    @Slot(object)
    def _on_done(self, result: object) -> None:
        self._finish("done", result)

    @Slot(str)
    def _on_error(self, message: str) -> None:
        self._finish("error", message)

    @Slot()
    def _on_cancel(self) -> None:
        self._finish("cancel")

    def _finish(self, kind: str, *args: Any) -> None:
        if self.thread is not None:
            self.thread.quit()
            self.thread.wait(10000)
        self._cleanup()
        cb = self._callbacks.get(kind)
        if cb:
            cb(*args)

    def cancel(self) -> None:
        if self.worker is not None:
            self.worker.token.cancel()

    def _cleanup(self) -> None:
        if self.thread is not None:
            self.thread.deleteLater()
        if self.worker is not None:
            self.worker.deleteLater()
        self.thread = None
        self.worker = None

    def wait(self, ms: int = 5000) -> None:
        if self.thread is not None:
            self.thread.wait(ms)
