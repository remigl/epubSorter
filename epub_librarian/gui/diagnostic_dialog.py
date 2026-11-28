"""Runs the LLM diagnosis in the background and shows the result live."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.config.settings import LLMSettings
from epub_librarian.gui.workers import TaskRunner
from epub_librarian.llm.diagnose import DiagnosticReport, diagnose

_BACKGROUND: list[TaskRunner] = []  # diagnoses still running after their dialog was closed

LABELS = {"schema": "Schéma JSON strict", "json": "JSON simple", "off": "Désactivée"}


class DiagnosticDialog(QDialog):
    def __init__(self, settings: LLMSettings, taxonomy: Taxonomy, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Diagnostic du modèle local")
        self.resize(760, 520)
        self.report: DiagnosticReport | None = None
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.status = QLabel("Diagnostic en cours… (le premier appel charge le modèle en mémoire)")
        self.status.setObjectName("muted")
        self.btn_apply = QPushButton("Appliquer la recommandation")
        self.btn_apply.setObjectName("primary")
        self.btn_apply.setEnabled(False)
        self.btn_apply.clicked.connect(self.accept)
        close = QPushButton("Fermer")
        close.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(self.status, 1)
        row.addWidget(self.btn_apply)
        row.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addWidget(self.text, 1)
        lay.addLayout(row)
        self.runner = TaskRunner(self)

        def task(progress: Any, cancel: Any) -> DiagnosticReport:
            return diagnose(settings, taxonomy, progress)

        self.runner.start(task, on_done=self._done, on_error=self._error,
                          on_progress=lambda i, t, m: self.text.appendPlainText(f"[{i}/{t}] {m}"),
                          on_cancel=lambda: None)  # fmt: skip

    @property
    def recommended(self) -> str | None:
        return self.report.recommended_structured if self.report else None

    def _done(self, report: DiagnosticReport) -> None:
        self.report = report
        self.text.appendPlainText("\n" + report.to_text())
        if report.ok:
            self.status.setText(
                f"Recommandation : sortie structurée « {LABELS[report.recommended_structured or 'schema']} »"
            )
            self.btn_apply.setEnabled(True)
        else:
            self.status.setText("Le modèle ne fonctionne pas encore : voir les conseils ci-dessus.")

    def _error(self, message: str) -> None:
        self.text.appendPlainText(f"\nErreur : {message}")
        self.status.setText("Diagnostic interrompu")

    def reject(self) -> None:
        if self.runner.busy:
            # Let the request finish quietly in the background instead of killing the thread.
            runner = self.runner
            runner.setParent(None)
            _BACKGROUND.append(runner)
            runner._callbacks = {
                "done": lambda *_: _BACKGROUND.remove(runner),
                "error": lambda *_: _BACKGROUND.remove(runner),
                "cancel": lambda *_: _BACKGROUND.remove(runner),
                "progress": lambda *_: None,
            }
        super().reject()
