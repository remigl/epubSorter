"""Duplicate groups: keep both / keep the best (others -> "Doublons" folder) / ignore. Never delete."""

from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from epub_librarian.core.models import BookFile, DuplicateGroup
from epub_librarian.duplicates.detector import quality_score

RESOLUTION_LABEL = {
    "default": "proposition par défaut",
    "keep_all": "conserver tous",
    "keep_best": "garder le meilleur",
    "ignore": "ignoré",
}


class DuplicatesView(QWidget):
    resolution_changed = Signal(int, str)  # group id, resolution

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.groups: list[DuplicateGroup] = []
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Groupe / fichier", "Taille", "Qualité", "Décision"])
        self.tree.setColumnWidth(0, 640)
        self.tree.setAlternatingRowColors(True)
        info = QLabel(
            "Les doublons ne sont jamais supprimés. « Garder le meilleur » déplace les autres copies dans le "
            "dossier « Doublons » de la bibliothèque, que vous pourrez vider vous-même."
        )
        info.setWordWrap(True)
        info.setObjectName("muted")
        self.btn_keep_all = QPushButton("Conserver tous")
        self.btn_keep_best = QPushButton("Choisir le meilleur ★")
        self.btn_ignore = QPushButton("Ignorer")
        self.btn_keep_all.clicked.connect(lambda: self._resolve("keep_all"))
        self.btn_keep_best.clicked.connect(lambda: self._resolve("keep_best"))
        self.btn_ignore.clicked.connect(lambda: self._resolve("ignore"))
        row = QHBoxLayout()
        for b in (self.btn_keep_all, self.btn_keep_best, self.btn_ignore):
            row.addWidget(b)
        row.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addWidget(info)
        lay.addWidget(self.tree, 1)
        lay.addLayout(row)

    def set_groups(self, groups: list[DuplicateGroup], books: list[BookFile]) -> None:
        self.groups = groups
        by_path = {b.path: b for b in books}
        self.tree.clear()
        for g in groups:
            label = {"exact": "Doublon exact", "format": "Même livre, autre format"}.get(
                g.kind, "Doublon probable"
            )
            top = QTreeWidgetItem(
                [
                    f"{label} — confiance {g.confidence:.0%} — {g.reason}",
                    "",
                    "",
                    RESOLUTION_LABEL[g.resolution],
                ]
            )
            top.setData(0, Qt.ItemDataRole.UserRole, g.group_id)
            font = top.font(0)
            font.setBold(True)
            top.setFont(0, font)
            for p in g.paths:
                b = by_path.get(p)
                size = f"{b.size / 1024:.0f} Ko" if b else ""
                q = f"{quality_score(b):.1f}" if b else ""
                child = QTreeWidgetItem([("★ " if p == g.best_path else "    ") + p, size, q, ""])
                child.setToolTip(0, os.path.basename(p))
                child.setData(0, Qt.ItemDataRole.UserRole, g.group_id)
                top.addChild(child)
            self.tree.addTopLevelItem(top)
            top.setExpanded(True)

    def _resolve(self, resolution: str) -> None:
        item = self.tree.currentItem()
        if item is None:
            return
        gid = item.data(0, Qt.ItemDataRole.UserRole)
        if gid is None:
            return
        for g in self.groups:
            if g.group_id == gid:
                g.resolution = resolution
                top = item if item.parent() is None else item.parent()
                top.setText(3, RESOLUTION_LABEL[resolution])
        self.resolution_changed.emit(int(gid), resolution)
