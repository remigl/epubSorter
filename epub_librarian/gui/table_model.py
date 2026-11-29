"""Table of proposals (one row per file) + filtering proxy."""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor

from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.core.models import ConfidenceLevel, Proposal, ProposalAction
from epub_librarian.core.text import fold
from epub_librarian.metadata.authors import display_name

COLUMNS = ["", "État", "Fichier actuel", "Titre", "Auteur", "Genre", "Destination proposée", "Confiance"]
COL_CHECK, COL_STATE, COL_FILE, COL_TITLE, COL_AUTHOR, COL_GENRE, COL_DEST, COL_CONF = range(8)

STATE_LABEL = {
    ConfidenceLevel.HIGH: "✓ Haute",
    ConfidenceLevel.REVIEW: "⚠ À vérifier",
    ConfidenceLevel.LOW: "? Inconnu",
}
ACTION_LABEL = {
    ProposalAction.DUPLICATE: "⧉ Doublon",
    ProposalAction.SKIP: "✕ Ignoré",
    ProposalAction.NONE: "= En place",
}

Index = QModelIndex | QPersistentModelIndex


class ProposalTableModel(QAbstractTableModel):
    selection_edited = Signal()  # the user checked / unchecked something (to be saved)

    def __init__(self, taxonomy: Taxonomy, palette: dict[str, str], parent: Any = None) -> None:
        super().__init__(parent)
        self.taxonomy = taxonomy
        self.palette = palette
        self.proposals: list[Proposal] = []
        self.destination = ""
        self.edited: dict[str, Proposal] = {}

    # ------------------------------------------------------------------ data
    def set_proposals(self, proposals: list[Proposal], destination: str) -> None:
        self.beginResetModel()
        self.proposals = list(proposals)
        self.destination = destination
        self.endResetModel()

    def update_proposals(self, proposals: list[Proposal], destination: str) -> bool:
        """Same books in the same order (a rebuilt preview): rows are updated in place, so the
        sort, the scroll position and the selection of the view do not move. Returns False when a
        full reset was needed."""
        same = [p.source_path for p in proposals] == [p.source_path for p in self.proposals]
        if not same or not proposals:
            self.set_proposals(proposals, destination)
            return False
        self.proposals = list(proposals)
        self.destination = destination
        self.dataChanged.emit(self.index(0, 0), self.index(len(self.proposals) - 1, len(COLUMNS) - 1))
        return True

    def proposal(self, row: int) -> Proposal | None:
        return self.proposals[row] if 0 <= row < len(self.proposals) else None

    def row_of(self, source_path: str) -> int:
        for i, p in enumerate(self.proposals):
            if p.source_path == source_path:
                return i
        return -1

    def refresh_row(self, row: int) -> None:
        self.dataChanged.emit(self.index(row, 0), self.index(row, len(COLUMNS) - 1))

    def rowCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self.proposals)

    def columnCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def _genre_label(self, p: Proposal) -> str:
        c = p.classification
        if c is None:
            return ""
        folder = (
            self.taxonomy.genre_folder(c.book_type, c.genre) or self.taxonomy.type_folder(c.book_type) or "?"
        )
        return folder

    def _dest_label(self, p: Proposal) -> str:
        if not p.destination_path or p.action == ProposalAction.SKIP:
            return "—"
        try:
            return os.path.relpath(p.destination_path, self.destination)
        except ValueError:
            return p.destination_path

    def data(self, index: Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        p = self.proposals[index.row()]
        col = index.column()
        c = p.classification
        if role == Qt.ItemDataRole.CheckStateRole and col == COL_CHECK:
            if not p.will_change:
                return None
            return Qt.CheckState.Checked if p.selected else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DisplayRole:
            if col == COL_STATE:
                return ACTION_LABEL.get(p.action) or STATE_LABEL[p.level]
            if col == COL_FILE:
                return os.path.basename(p.source_path)
            if col == COL_TITLE:
                return (c.title if c else None) or "—"
            if col == COL_AUTHOR:
                return " ; ".join(display_name(a) for a in c.authors) if c and c.authors else "—"
            if col == COL_GENRE:
                return self._genre_label(p)
            if col == COL_DEST:
                return self._dest_label(p)
            if col == COL_CONF:
                return f"{p.confidence:.0%}"
        if role == Qt.ItemDataRole.ToolTipRole:
            lines = [p.source_path]
            if p.destination_path:
                lines.append(f"→ {p.destination_path}")
            lines += [f"• {n}" for n in p.notes]
            if p.error:
                lines.append(f"Erreur : {p.error}")
            return "\n".join(lines)
        if role == Qt.ItemDataRole.ForegroundRole and col in (COL_STATE, COL_CONF):
            if p.error or p.action == ProposalAction.SKIP:
                return QColor(self.palette["muted"])
            return QColor(
                {ConfidenceLevel.HIGH: self.palette["ok"], ConfidenceLevel.REVIEW: self.palette["warn"]}.get(
                    p.level, self.palette["bad"]
                )
            )
        if role == Qt.ItemDataRole.UserRole:  # sort key
            return {COL_CONF: p.confidence, COL_CHECK: int(p.selected)}.get(col)
        return None

    def flags(self, index: Index) -> Qt.ItemFlag:
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.column() == COL_CHECK and self.proposals[index.row()].will_change:
            base |= Qt.ItemFlag.ItemIsUserCheckable
        return base

    def setData(self, index: Index, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:
        if role == Qt.ItemDataRole.CheckStateRole and index.column() == COL_CHECK:
            p = self.proposals[index.row()]
            if not p.will_change:
                return False
            try:
                checked = Qt.CheckState(value) == Qt.CheckState.Checked
            except (ValueError, TypeError):
                checked = bool(value)
            p.selected = checked
            self.refresh_row(index.row())
            self._edited(p)
            return True
        return False

    def set_selected(self, row: int, selected: bool) -> None:
        p = self.proposal(row)
        if p is not None and p.will_change:
            p.selected = selected
            self.refresh_row(row)
            self._edited(p)

    def _edited(self, p: Proposal) -> None:
        self.edited[p.source_path] = p
        self.selection_edited.emit()

    def take_edited(self) -> list[Proposal]:
        out = list(self.edited.values())
        self.edited.clear()
        return out

    def selected_count(self) -> int:
        return sum(1 for p in self.proposals if p.selected and p.will_change and p.destination_path)


class ProposalFilter(QSortFilterProxyModel):
    MODES = ("all", "high", "review", "low", "duplicates", "errors", "selected")

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.mode = "all"
        self.text = ""
        self.setSortRole(Qt.ItemDataRole.DisplayRole)

    def _refilter(self, change: Any) -> None:
        if hasattr(self, "beginFilterChange") and hasattr(self, "endFilterChange"):
            # Qt >= 6.10: invalidateFilter() is deprecated
            self.beginFilterChange()
            change()
            self.endFilterChange()
        else:  # pragma: no cover - older Qt
            change()
            self.invalidateFilter()

    def set_mode(self, mode: str) -> None:
        self._refilter(lambda: setattr(self, "mode", mode))

    def set_text(self, text: str) -> None:
        self._refilter(lambda: setattr(self, "text", fold(text)))

    def filterAcceptsRow(self, source_row: int, source_parent: Index) -> bool:
        model = self.sourceModel()
        assert isinstance(model, ProposalTableModel)
        p = model.proposal(source_row)
        if p is None:
            return False
        m = self.mode
        if m == "high" and not (p.level == ConfidenceLevel.HIGH and not p.error):
            return False
        if m == "review" and p.level != ConfidenceLevel.REVIEW:
            return False
        if m == "low" and not (p.level == ConfidenceLevel.LOW and not p.error):
            return False
        if m == "duplicates" and p.duplicate_group is None:
            return False
        if m == "errors" and not p.error:
            return False
        if m == "selected" and not (p.selected and p.will_change):
            return False
        if self.text:
            c = p.classification
            hay = fold(" ".join([os.path.basename(p.source_path), (c.title or "") if c else "", " ".join(c.authors) if c else "",
                                 (c.series or "") if c else "", p.destination_path or ""]))  # fmt: skip
            return all(tok in hay for tok in self.text.split())
        return True

    def lessThan(self, left: Index, right: Index) -> bool:
        model = self.sourceModel()
        if left.column() in (COL_CONF, COL_CHECK):
            a = model.data(left, Qt.ItemDataRole.UserRole) or 0
            b = model.data(right, Qt.ItemDataRole.UserRole) or 0
            return a < b
        return str(model.data(left) or "").lower() < str(model.data(right) or "").lower()
