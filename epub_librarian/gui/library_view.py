"""Library tab: browse the organised library, correct books; files follow in the background.

Saving a correction writes the metadata into the file and moves the book (and the books whose place
depends on it: other volumes of a series, other books of a renamed author) to where the rules now
put it. Everything goes through the service: journaled, verified, undoable from the History tab.
"""

from __future__ import annotations

import os
from collections import Counter
from typing import Any, Callable

from PySide6.QtCore import (
    QAbstractTableModel,
    QItemSelectionModel,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableView,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.core.models import BookFile, Classification, Proposal, ProposalAction
from epub_librarian.core.services import LibraryService, LibraryState
from epub_librarian.core.text import fold
from epub_librarian.formats import read_cover
from epub_librarian.metadata.authors import canonical_author, display_name
from epub_librarian.metadata.series import format_series_number

LIB_COLUMNS = ["Titre", "Auteur", "Genre", "Série", "Tome", "Format", "Emplacement", "État"]
L_TITLE, L_AUTHOR, L_GENRE, L_SERIES, L_NUMBER, L_FORMAT, L_PLACE, L_STATE = range(8)
FIELDS = ("title", "authors", "book_type", "genre", "series", "series_number", "language", "isbn")
MIXED = "(valeurs différentes)"


class LibraryRow:
    __slots__ = ("book", "proposal", "cls", "rel_dir", "pending")

    def __init__(self, book: BookFile, proposal: Proposal | None, root: str) -> None:
        self.book = book
        self.proposal = proposal
        self.cls: Classification | None = proposal.classification if proposal else None
        self.rel_dir = os.path.relpath(os.path.dirname(book.path), root)
        if self.rel_dir == ".":
            self.rel_dir = ""
        self.pending = False

    @property
    def path(self) -> str:
        return self.book.path

    def values(self) -> dict[str, Any]:
        c = self.cls
        if c is None:
            return {f: None for f in FIELDS}
        return {"title": c.title, "authors": list(c.authors), "book_type": c.book_type, "genre": c.genre,
                "series": c.series, "series_number": c.series_number, "language": c.language,
                "isbn": c.isbn}  # fmt: skip


class LibraryTableModel(QAbstractTableModel):
    def __init__(self, taxonomy: Taxonomy, parent: Any = None) -> None:
        super().__init__(parent)
        self.taxonomy = taxonomy
        self.rows: list[LibraryRow] = []
        self.root = ""

    def set_taxonomy(self, taxonomy: Taxonomy) -> None:
        self.beginResetModel()
        self.taxonomy = taxonomy
        self.endResetModel()

    def set_state(self, state: LibraryState | None) -> None:
        self.beginResetModel()
        self.rows = []
        self.root = state.root if state else ""
        if state is not None:
            by_path = {p.source_path: p for p in state.plan.proposals}
            self.rows = [LibraryRow(b, by_path.get(b.path), state.root) for b in state.analysis.books]
        self.endResetModel()

    def row(self, i: int) -> LibraryRow | None:
        return self.rows[i] if 0 <= i < len(self.rows) else None

    def row_of(self, path: str) -> int:
        return next((i for i, r in enumerate(self.rows) if r.path == path), -1)

    def mark_pending(self, shas: set[str]) -> None:
        for i, r in enumerate(self.rows):
            if r.book.sha256 in shas:
                r.pending = True
                self.dataChanged.emit(self.index(i, 0), self.index(i, len(LIB_COLUMNS) - 1))

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802, B008
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802, B008
        return 0 if parent.isValid() else len(LIB_COLUMNS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return LIB_COLUMNS[section]
        return None

    def state_text(self, r: LibraryRow) -> str:
        if r.pending:
            return "⏳ En cours…"
        p = r.proposal
        if r.book.error or p is None or p.error:
            return "✕ Illisible"
        if p.action == ProposalAction.NONE:
            return "✓ À sa place"
        if p.action == ProposalAction.MOVE and p.destination_path:
            return "→ " + os.path.relpath(os.path.dirname(p.destination_path), self.root)
        if p.action == ProposalAction.DUPLICATE:
            return "⧉ Doublon"
        if p.action == ProposalAction.UNSORTED:
            return "? À trier"
        return "—"

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        r = self.row(index.row())
        if r is None:
            return None
        col = index.column()
        c = r.cls
        if role == Qt.ItemDataRole.DisplayRole:
            if col == L_TITLE:
                return (c.title if c and c.title else None) or os.path.basename(r.path)
            if col == L_AUTHOR:
                return ", ".join(display_name(a) for a in c.authors) if c else ""
            if col == L_GENRE:
                if c is None:
                    return ""
                return (
                    self.taxonomy.genre_label(c.book_type, c.genre)
                    or self.taxonomy.type_label(c.book_type)
                    or ""
                )
            if col == L_SERIES:
                return (c.series or "") if c else ""
            if col == L_NUMBER:
                return format_series_number(c.series_number, 1) if c and c.series_number is not None else ""
            if col == L_FORMAT:
                return os.path.splitext(r.path)[1].lstrip(".").upper()
            if col == L_PLACE:
                return r.rel_dir
            if col == L_STATE:
                return self.state_text(r)
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == L_PLACE:
                return r.path
            if col == L_STATE and r.proposal and r.proposal.action == ProposalAction.MOVE:
                return "Les règles actuelles rangeraient ce livre ailleurs : « Réorganiser toute la bibliothèque »"
        if role == Qt.ItemDataRole.UserRole:  # numeric sort for volumes
            if col == L_NUMBER:
                return c.series_number if c and c.series_number is not None else -1.0
        return None


class LibraryFilter(QSortFilterProxyModel):
    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.prefix: str | None = None  # relative folder ("" = everything)
        self.text = ""

    def _refilter(self, change: Callable[[], None]) -> None:
        if hasattr(self, "beginFilterChange") and hasattr(self, "endFilterChange"):
            self.beginFilterChange()
            change()
            self.endFilterChange()
        else:  # pragma: no cover - older Qt
            change()
            self.invalidateFilter()

    def set_prefix(self, prefix: str | None) -> None:
        self._refilter(lambda: setattr(self, "prefix", prefix))

    def set_text(self, text: str) -> None:
        self._refilter(lambda: setattr(self, "text", fold(text)))

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:  # noqa: N802
        model = self.sourceModel()
        assert isinstance(model, LibraryTableModel)
        r = model.row(source_row)
        if r is None:
            return False
        if self.prefix:
            if not (r.rel_dir == self.prefix or r.rel_dir.startswith(self.prefix + os.sep)):
                return False
        if self.text:
            c = r.cls
            hay = fold(" ".join([os.path.basename(r.path), r.rel_dir, (c.title or "") if c else "",
                                 " ".join(c.authors) if c else "", (c.series or "") if c else ""]))  # fmt: skip
            return all(tok in hay for tok in self.text.split())
        return True

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:  # noqa: N802
        model = self.sourceModel()
        if left.column() == L_NUMBER:
            return (model.data(left, Qt.ItemDataRole.UserRole) or -1) < (
                model.data(right, Qt.ItemDataRole.UserRole) or -1
            )
        return str(model.data(left) or "").lower() < str(model.data(right) or "").lower()


class BookEditor(QFrame):
    """Fields of one or several books. Only the fields the user touches change for a multi-selection."""

    submitted = Signal(dict, list)  # {sha256: overrides}, [(current author, new author)]
    open_folder_requested = Signal(str)

    def __init__(self, taxonomy: Taxonomy, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.taxonomy = taxonomy
        self.rows: list[LibraryRow] = []
        self.dirty: set[str] = set()
        self.setMinimumWidth(360)

        self.cover = QLabel("Aucune\ncouverture")
        self.cover.setObjectName("cover")
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setFixedSize(120, 176)
        self.info = QLabel("Sélectionnez un ou plusieurs livres")
        self.info.setObjectName("muted")
        self.info.setWordWrap(True)
        top = QHBoxLayout()
        top.addWidget(self.cover)
        top.addWidget(self.info, 1)

        self.title_edit = QLineEdit()
        self.authors_edit = QLineEdit()
        self.authors_edit.setPlaceholderText("Prénom Nom ; Prénom Nom")
        self.author_everywhere = QCheckBox("Renommer cet auteur dans toute la bibliothèque")
        self.author_everywhere.setChecked(True)
        self.type_combo = QComboBox()
        for tid in taxonomy.type_ids:
            self.type_combo.addItem(taxonomy.type_label(tid) or tid, tid)
        self.genre_combo = QComboBox()
        self.series_edit = QLineEdit()
        self.number_edit = QLineEdit()
        self.number_edit.setPlaceholderText("ex. 2")
        self.language_edit = QLineEdit()
        self.language_edit.setPlaceholderText("ex. fr, en")
        self.isbn_edit = QLineEdit()

        for key, w in (("title", self.title_edit), ("authors", self.authors_edit), ("series", self.series_edit),
                       ("series_number", self.number_edit), ("language", self.language_edit),
                       ("isbn", self.isbn_edit)):  # fmt: skip
            w.textEdited.connect(lambda _t, k=key: self._touch(k))
        self.type_combo.activated.connect(self._type_chosen)
        self.genre_combo.activated.connect(lambda _i: self._touch("genre"))

        form = QFormLayout()
        form.addRow("Titre", self.title_edit)
        form.addRow("Auteur(s)", self.authors_edit)
        form.addRow("", self.author_everywhere)
        form.addRow("Type", self.type_combo)
        form.addRow("Genre", self.genre_combo)
        form.addRow("Série", self.series_edit)
        form.addRow("Tome", self.number_edit)
        form.addRow("Langue", self.language_edit)
        form.addRow("ISBN", self.isbn_edit)

        self.hint = QLabel(
            "Enregistrer écrit les métadonnées dans le fichier et range le livre selon vos changements "
            "(en arrière-plan, annulable depuis l'Historique)."
        )
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        self.btn_save = QPushButton("Enregistrer  (Ctrl+S)")
        self.btn_save.setObjectName("primary")
        self.btn_save.clicked.connect(self.submit)
        self.btn_reset = QPushButton("Rétablir")
        self.btn_reset.clicked.connect(lambda: self.set_rows(self.rows))
        self.btn_folder = QPushButton("Ouvrir le dossier")
        self.btn_folder.clicked.connect(self._open_folder)
        self.btn_open = QPushButton("Ouvrir le livre")
        self.btn_open.clicked.connect(self._open_book)
        buttons = QHBoxLayout()
        for b in (self.btn_save, self.btn_reset):
            buttons.addWidget(b)
        buttons2 = QHBoxLayout()
        for b in (self.btn_folder, self.btn_open):
            buttons2.addWidget(b)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addLayout(form)
        lay.addWidget(self.hint)
        lay.addLayout(buttons)
        lay.addLayout(buttons2)
        lay.addStretch(1)
        self.set_rows([])

    # ------------------------------------------------------------------ display
    def _fill_genres(self, type_id: str | None, genre: str | None) -> None:
        self.genre_combo.clear()
        self.genre_combo.addItem("—", None)
        for gid in self.taxonomy.genre_ids(type_id) if type_id else []:
            folder = self.taxonomy.genre_folder(type_id, gid)
            label = self.taxonomy.genre_label(type_id, gid) or gid
            self.genre_combo.addItem(label if folder in (None, label) else f"{label}  →  {folder}", gid)
        i = self.genre_combo.findData(genre)
        self.genre_combo.setCurrentIndex(max(0, i))

    def _type_chosen(self, _i: int) -> None:
        self._touch("book_type")
        self._touch("genre")
        self._fill_genres(self.type_combo.currentData(), None)

    def _touch(self, key: str) -> None:
        self.dirty.add(key)
        self.btn_save.setEnabled(bool(self.rows))

    def set_rows(self, rows: list[LibraryRow]) -> None:
        self.rows = [r for r in rows if r.cls is not None and not r.book.error]
        self.dirty = set()
        enabled = bool(self.rows)
        for w in (self.title_edit, self.authors_edit, self.type_combo, self.genre_combo, self.series_edit,
                  self.number_edit, self.language_edit, self.isbn_edit, self.btn_reset, self.author_everywhere):  # fmt: skip
            w.setEnabled(enabled)
        self.btn_save.setEnabled(False)
        self.btn_folder.setEnabled(bool(rows))
        self.btn_open.setEnabled(len(rows) == 1)
        self.title_edit.setEnabled(len(self.rows) == 1)  # one title per book
        self.number_edit.setEnabled(len(self.rows) == 1)

        def common(key: str) -> tuple[Any, bool]:
            vals = [r.values()[key] for r in self.rows]
            if not vals:
                return None, False
            first = vals[0]
            return first, all(v == first for v in vals)

        def put(edit: QLineEdit, key: str, fmt: Callable[[Any], str] = lambda v: str(v)) -> None:
            v, same = common(key)
            edit.setText(fmt(v) if same and v not in (None, "", []) else "")
            edit.setPlaceholderText(MIXED if not same else edit.property("ph") or "")

        for e in (self.title_edit, self.authors_edit, self.series_edit, self.number_edit, self.language_edit,
                  self.isbn_edit):  # fmt: skip
            if e.property("ph") is None:
                e.setProperty("ph", e.placeholderText())
        put(self.title_edit, "title")
        put(self.authors_edit, "authors", lambda v: " ; ".join(display_name(a) for a in v))
        put(self.series_edit, "series")
        put(self.number_edit, "series_number", lambda v: format_series_number(v, 1))
        put(self.language_edit, "language")
        put(self.isbn_edit, "isbn")
        t, same_t = common("book_type")
        g, same_g = common("genre")
        self.type_combo.setCurrentIndex(max(0, self.type_combo.findData(t)) if same_t else 0)
        self._fill_genres(t if same_t else None, g if same_g else None)

        if not rows:
            self.info.setText("Sélectionnez un ou plusieurs livres")
            self.cover.setPixmap(QPixmap())
            self.cover.setText("Aucune\ncouverture")
        elif len(rows) == 1:
            r = rows[0]
            self.info.setText(f"<b>{os.path.basename(r.path)}</b><br>{r.rel_dir or '(racine)'}"
                              + ("<br>✕ fichier illisible" if r.book.error else ""))  # fmt: skip
            self._load_cover(r.path)
        else:
            self.info.setText(
                f"<b>{len(rows)} livres sélectionnés</b><br>Seuls les champs que vous modifiez seront changés."
            )
            self.cover.setPixmap(QPixmap())
            self.cover.setText(f"{len(rows)}\nlivres")

    def _load_cover(self, path: str) -> None:
        data = None
        try:
            data = read_cover(path)
        except Exception:
            data = None
        pix = QPixmap()
        if data and pix.loadFromData(data):
            self.cover.setPixmap(pix.scaled(self.cover.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))  # fmt: skip
        else:
            self.cover.setPixmap(QPixmap())
            self.cover.setText("Aucune\ncouverture")

    # ------------------------------------------------------------------ edits
    def changes(self) -> dict[str, Any]:
        """Fields modified by the user, as overrides."""
        out: dict[str, Any] = {}
        d = self.dirty
        if "title" in d and self.title_edit.text().strip():
            out["title"] = self.title_edit.text().strip()
        if "authors" in d and self.authors_edit.text().strip():
            out["authors"] = [canonical_author(a.strip()) or a.strip()
                              for a in self.authors_edit.text().replace(";", "\n").splitlines() if a.strip()]  # fmt: skip
        if "book_type" in d:
            out["book_type"] = self.type_combo.currentData()
        if "genre" in d:
            out["genre"] = self.genre_combo.currentData()
            if "book_type" not in out and out["genre"] is None:
                out["book_type"] = self.type_combo.currentData()
        if "series" in d:
            out["series"] = self.series_edit.text().strip() or None
        if "series_number" in d:
            txt = self.number_edit.text().strip().replace(",", ".")
            try:
                out["series_number"] = float(txt) if txt else None
            except ValueError:
                pass
        if "language" in d and self.language_edit.text().strip():
            out["language"] = self.language_edit.text().strip().lower()
        if "isbn" in d:
            out["isbn"] = self.isbn_edit.text().strip() or None
        return out

    def submit(self) -> None:
        if not self.rows or not self.dirty:
            return
        changes = self.changes()
        if not changes:
            return
        edits: dict[str, dict[str, Any]] = {}
        renames: list[tuple[str, str]] = []
        for r in self.rows:
            # Saving confirms the book as displayed (so a book "A Trier" gets its real place) + the changes.
            ov = {k: v for k, v in r.values().items() if v not in (None, [], "")}
            ov.update(changes)
            edits[r.book.sha256] = ov
            if "authors" in changes and self.author_everywhere.isChecked() and r.cls and r.cls.authors:
                pair = (r.cls.authors[0], changes["authors"][0])
                if pair[0] != pair[1] and pair not in renames:
                    renames.append(pair)
        self.dirty = set()
        self.btn_save.setEnabled(False)
        self.submitted.emit(edits, renames)

    def _open_folder(self) -> None:
        if self.rows or self.info.text():
            path = self.rows[0].path if self.rows else ""
            if path:
                self.open_folder_requested.emit(os.path.dirname(path))

    def _open_book(self) -> None:
        if len(self.rows) == 1:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.rows[0].path))


class LibraryView(QWidget):
    """The "Ma bibliothèque" tab."""

    reorganize_requested = Signal(str)  # library root
    changed = Signal()  # files were moved / corrected (history to refresh)

    def __init__(
        self,
        service: LibraryService,
        runner: Any,
        root_getter: Callable[[], str],
        on_progress: Callable[[int, int, str], None],
        on_status: Callable[[str], None],
        on_busy_changed: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.service = service
        self.runner = runner
        self.root_getter = root_getter
        self.on_progress = on_progress
        self.on_status = on_status
        self.on_busy_changed = on_busy_changed
        self.state: LibraryState | None = None
        self.stale = True
        self.pending: dict[str, dict[str, Any]] = {}
        self.pending_renames: list[tuple[str, str]] = []
        self._select_after: list[str] = []
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.timeout.connect(self._run_pending)

        self.model = LibraryTableModel(service.taxonomy)
        self.proxy = LibraryFilter(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setDynamicSortFilter(False)  # nothing jumps while browsing / editing

        bar = QHBoxLayout()
        self.root_label = QLabel()
        self.root_label.setObjectName("muted")
        self.btn_load = QPushButton("Actualiser  (F5)")
        self.btn_load.clicked.connect(self.load)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Rechercher (titre, auteur, série, dossier)…")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(300)
        self.search.textChanged.connect(self.proxy.set_text)
        self.btn_reorganize = QPushButton("Réorganiser toute la bibliothèque…")
        self.btn_reorganize.setToolTip(
            "Recalcule le rangement de tous les livres avec les règles actuelles et l'affiche dans "
            "l'onglet Organisation pour validation."
        )
        self.btn_reorganize.clicked.connect(lambda: self.reorganize_requested.emit(self.root()))
        bar.addWidget(self.root_label, 1)
        bar.addWidget(self.search)
        bar.addWidget(self.btn_load)
        bar.addWidget(self.btn_reorganize)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Dossiers", "Livres"])
        self.tree.setMinimumWidth(220)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.currentItemChanged.connect(self._tree_changed)

        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        for col, w in ((L_TITLE, 240), (L_AUTHOR, 170), (L_GENRE, 120), (L_SERIES, 140), (L_NUMBER, 50),
                       (L_FORMAT, 55), (L_PLACE, 220)):  # fmt: skip
            self.table.setColumnWidth(col, w)
        self.table.horizontalHeader().setSectionResizeMode(L_STATE, QHeaderView.ResizeMode.Stretch)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._selection_changed())
        self.table.doubleClicked.connect(lambda _i: self.editor.authors_edit.setFocus())

        self.editor = BookEditor(service.taxonomy)
        self.editor.submitted.connect(self.submit)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.tree)
        split.addWidget(self.table)
        split.addWidget(self.editor)
        split.setStretchFactor(1, 3)
        split.setSizes([240, 900, 380])

        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.addLayout(bar)
        lay.addWidget(split, 1)
        lay.addWidget(self.summary)
        self._update_root_label()

    # ------------------------------------------------------------------ helpers
    def root(self) -> str:
        return os.path.abspath(self.root_getter()) if self.root_getter() else ""

    def _update_root_label(self) -> None:
        r = self.root()
        self.root_label.setText(f"📚 {r}" if r else "Choisissez le dossier de la bibliothèque (en haut).")

    def selected_rows(self) -> list[LibraryRow]:
        out = []
        for idx in self.table.selectionModel().selectedRows():
            r = self.model.row(self.proxy.mapToSource(idx).row())
            if r is not None:
                out.append(r)
        return out

    def _selection_changed(self) -> None:
        self.editor.set_rows(self.selected_rows())

    def _tree_changed(self, item: QTreeWidgetItem | None, _prev: Any) -> None:
        self.proxy.set_prefix(item.data(0, Qt.ItemDataRole.UserRole) if item else None)

    def _fill_tree(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        counts: Counter[str] = Counter()
        for r in self.model.rows:
            parts = r.rel_dir.split(os.sep) if r.rel_dir else []
            for i in range(1, min(len(parts), 2) + 1):
                counts[os.sep.join(parts[:i])] += 1
        top = QTreeWidgetItem(["Toute la bibliothèque", str(len(self.model.rows))])
        top.setData(0, Qt.ItemDataRole.UserRole, "")
        self.tree.addTopLevelItem(top)
        items: dict[str, QTreeWidgetItem] = {}
        for key in sorted(counts, key=lambda k: fold(k)):
            parent = items.get(os.path.dirname(key), top) if os.sep in key else top
            it = QTreeWidgetItem([os.path.basename(key), str(counts[key])])
            it.setData(0, Qt.ItemDataRole.UserRole, key)
            parent.addChild(it)
            items[key] = it
        top.setExpanded(True)
        self.tree.setCurrentItem(top)
        self.tree.blockSignals(False)
        self.proxy.set_prefix("")

    def _show_state(self, state: LibraryState) -> None:
        selected = self._select_after or [r.path for r in self.selected_rows()]
        self._select_after = []
        prefix = self.proxy.prefix
        self.state = state
        self.stale = False
        self.model.set_state(state)
        self._fill_tree()
        if prefix:
            self._select_tree(prefix)
        if self.proxy.sortColumn() >= 0:
            self.proxy.sort(self.proxy.sortColumn(), self.proxy.sortOrder())
        self._reselect(selected)
        n = len(self.model.rows)
        misplaced = sum(1 for r in self.model.rows if r.proposal and r.proposal.action == ProposalAction.MOVE)
        text = f"{n} livre(s)."
        if misplaced:
            text += (f" {misplaced} livre(s) ne suivent pas les règles actuelles (colonne État) : "
                     "« Réorganiser toute la bibliothèque » pour les ranger.")  # fmt: skip
        self.summary.setText(text)
        self._update_root_label()

    def _select_tree(self, prefix: str) -> None:
        it = self.tree.topLevelItem(0)
        stack = [it] if it else []
        while stack:
            cur = stack.pop()
            if cur.data(0, Qt.ItemDataRole.UserRole) == prefix:
                self.tree.setCurrentItem(cur)
                return
            stack.extend(cur.child(i) for i in range(cur.childCount()))

    def _reselect(self, paths: list[str]) -> None:
        sel = self.table.selectionModel()
        sel.clearSelection()
        first = None
        for p in paths:
            row = self.model.row_of(p)
            idx = self.proxy.mapFromSource(self.model.index(row, 0)) if row >= 0 else QModelIndex()
            if idx.isValid():
                sel.select(
                    idx, QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
                )
                first = first or idx
        if first is not None:
            self.table.setCurrentIndex(first)
            sel.select(
                first, QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
            )
            self.table.scrollTo(first)
        self._selection_changed()

    def set_taxonomy(self, taxonomy: Taxonomy) -> None:
        self.model.set_taxonomy(taxonomy)
        self.editor.taxonomy = taxonomy
        self.stale = True

    # ------------------------------------------------------------------ tasks
    def ensure_loaded(self) -> None:
        if not (self.stale and self.root() and os.path.isdir(self.root())):
            return
        if not self.runner.busy:
            self.load()
        elif self.isVisible():  # shown while another task runs: loaded as soon as it ends
            self._retry.start(1000)

    def load(self) -> None:
        root = self.root()
        self._update_root_label()
        if not root or not os.path.isdir(root):
            self.summary.setText(
                "Le dossier de la bibliothèque n'existe pas encore : organisez d'abord des livres."
            )
            return
        if self.runner.busy:
            self.on_status("Une tâche est en cours : la bibliothèque sera chargée ensuite.")
            self.stale = True
            self._retry.start(1000)
            return
        self.on_status("Lecture de la bibliothèque…")

        def task(progress: Any, cancel: Any) -> LibraryState:
            return self.service.load_library(root, progress, cancel)

        self.runner.start(task, on_done=self._loaded, on_error=self._error, on_progress=self.on_progress,
                          on_cancel=self._cancelled)  # fmt: skip
        self.on_busy_changed()

    def _loaded(self, state: LibraryState) -> None:
        self._show_state(state)
        self.on_status(f"Bibliothèque : {len(state.analysis.books)} livre(s)")
        self.on_busy_changed()
        if self.pending:
            self._run_pending()

    def submit(self, edits: dict[str, dict[str, Any]], renames: list[tuple[str, str]]) -> None:
        """Queued: applied in the background as soon as no other task is running."""
        for sha, ov in edits.items():
            self.pending.setdefault(sha, {}).update(ov)
        for pair in renames:
            if pair not in self.pending_renames:
                self.pending_renames.append(pair)
        self._select_after = [r.path for r in self.selected_rows()]
        self.model.mark_pending(set(edits))
        self._run_pending()

    def _run_pending(self) -> None:
        if not self.pending and not self.pending_renames:
            if self.stale:
                self.ensure_loaded()
            return
        if self.runner.busy or self.state is None:
            self._retry.start(500)
            return
        edits, renames = self.pending, self.pending_renames
        self.pending, self.pending_renames = {}, []
        state, root = self.state, self.state.root
        self.on_status(f"Enregistrement de {len(edits) or len(renames)} correction(s)…")

        def task(progress: Any, cancel: Any) -> tuple[Any, LibraryState]:
            res = self.service.edit_library(state, edits, renames, progress, cancel)
            return res, self.service.load_library(root, None, cancel)

        self.runner.start(task, on_done=self._edited, on_error=self._error, on_progress=self.on_progress,
                          on_cancel=self._cancelled)  # fmt: skip
        self.on_busy_changed()

    def _edited(self, result: tuple[Any, LibraryState]) -> None:
        res, state = result
        moved = dict(res.moved)
        self._select_after = [moved.get(p, p) for p in self._select_after]
        self._show_state(state)
        a = res.apply
        parts = []
        if res.moved:
            parts.append(f"{len(res.moved)} livre(s) déplacé(s)")
        if a.metadata_written:
            parts.append(f"{a.metadata_written} fichier(s) aux métadonnées corrigées")
        if a.failed or a.metadata_failed:
            parts.append(f"{a.failed + a.metadata_failed} échec(s), fichiers intacts (voir le Journal)")
        self.on_status(("Bibliothèque : " + ", ".join(parts)) if parts else "Bibliothèque : rien à changer")
        self.on_busy_changed()
        self.changed.emit()
        if self.pending or self.pending_renames:
            self._run_pending()

    def _error(self, message: str) -> None:
        self.on_status(f"Bibliothèque : erreur — {message}")
        self.on_busy_changed()
        self.stale = True

    def _cancelled(self) -> None:
        self.on_status("Tâche annulée.")
        self.on_busy_changed()
        self.stale = True
