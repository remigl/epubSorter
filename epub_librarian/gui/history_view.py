from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

STATUS = {
    "applied": "appliqué",
    "partial": "partiel",
    "undone": "annulé",
    "failed": "échec",
    "running": "en cours",
}
KIND = {"organize": "Organisation", "edit": "Bibliothèque (corrections)", "undo": "Annulation"}


class HistoryView(QWidget):
    undo_requested = Signal(object)  # batch id or None (= last)
    refresh_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Lot", "Date", "Type", "Statut", "Fichiers", "Destination"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.btn_undo_last = QPushButton("↶ Annuler la dernière organisation")
        self.btn_undo_last.setObjectName("danger")
        self.btn_undo_sel = QPushButton("Annuler le lot sélectionné")
        self.btn_refresh = QPushButton("Rafraîchir")
        self.btn_undo_last.clicked.connect(lambda: self.undo_requested.emit(None))
        self.btn_undo_sel.clicked.connect(self._undo_selected)
        self.btn_refresh.clicked.connect(self.refresh_requested)
        info = QLabel("Chaque organisation est journalisée (SQLite + fichier .epub-librarian/journal dans la bibliothèque) "
                      "et peut être annulée : les fichiers retrouvent leur emplacement d'origine.")  # fmt: skip
        info.setWordWrap(True)
        info.setObjectName("muted")
        row = QHBoxLayout()
        row.addWidget(self.btn_undo_last)
        row.addWidget(self.btn_undo_sel)
        row.addStretch(1)
        row.addWidget(self.btn_refresh)
        lay = QVBoxLayout(self)
        lay.addWidget(info)
        lay.addWidget(self.table, 1)
        lay.addLayout(row)

    def set_batches(self, batches: list[dict[str, Any]]) -> None:
        self.table.setRowCount(0)
        for b in batches:
            r = self.table.rowCount()
            self.table.insertRow(r)
            values = [
                str(b["id"]), str(b["created_at"]).replace("T", " "), KIND.get(b["kind"], b["kind"]),
                STATUS.get(b["status"], b["status"]), f"{b['done_count']}/{b['op_count']}", b.get("destination") or "",
            ]  # fmt: skip
            for c, v in enumerate(values):
                self.table.setItem(r, c, QTableWidgetItem(v))
        self.table.resizeColumnsToContents()

    def _undo_selected(self) -> None:
        row = self.table.currentRow()
        if row >= 0:
            item = self.table.item(row, 0)
            if item:
                self.undo_requested.emit(int(item.text()))
