"""Main window: choose folders -> analyse -> review -> apply -> (undo)."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from typing import Any

from PySide6.QtCore import QItemSelectionModel, QModelIndex, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QDragEnterEvent, QDropEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from epub_librarian import APP_NAME, __version__
from epub_librarian.config.settings import AppConfig, save_config
from epub_librarian.core.logging_setup import LOGGER_NAME
from epub_librarian.core.models import ProposalAction
from epub_librarian.core.services import AnalysisResult, LibraryService
from epub_librarian.gui import theme as theme_mod
from epub_librarian.gui.duplicates_view import DuplicatesView
from epub_librarian.gui.history_view import HistoryView
from epub_librarian.gui.library_view import LibraryView
from epub_librarian.gui.log_handler import QtLogHandler
from epub_librarian.gui.review_panel import ReviewPanel
from epub_librarian.gui.settings_dialog import SettingsDialog
from epub_librarian.gui.table_model import (
    COL_AUTHOR,
    COL_CHECK,
    COL_CONF,
    COL_DEST,
    COL_FILE,
    COL_GENRE,
    COL_STATE,
    COL_TITLE,
    ProposalFilter,
    ProposalTableModel,
)
from epub_librarian.gui.workers import TaskRunner
from epub_librarian.llm.factory import PROVIDERS, privacy_status
from epub_librarian.organizer.planner import Plan

log = logging.getLogger(f"{LOGGER_NAME}.gui")


class MainWindow(QMainWindow):
    def __init__(self, service: LibraryService, config_path: str | None = None) -> None:
        super().__init__()
        self.service = service
        self.config: AppConfig = service.config
        self.config_path = config_path
        self.analysis: AnalysisResult | None = None
        self.plan: Plan | None = None
        self.runner = TaskRunner(self)
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1400, 860)
        self.setAcceptDrops(True)

        self.model = ProposalTableModel(service.taxonomy, theme_mod.colors(self.config.ui.theme), self)
        self.model.selection_edited.connect(self._schedule_save)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self._flush_decisions)
        self.proxy = ProposalFilter(self)
        self.proxy.setSourceModel(self.model)
        self._build_ui()
        self._install_log_handler()
        self._install_shortcuts()
        self._update_privacy_badge()
        self._update_buttons()
        self._refresh_history()

    # ================================================================== UI
    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 10, 14, 10)

        # ---- header
        header = QHBoxLayout()
        title = QLabel(APP_NAME)
        title.setObjectName("title")
        header.addWidget(title)
        header.addStretch(1)
        self.llm_label = QLabel()
        self.llm_label.setObjectName("muted")
        self.privacy_badge = QLabel()
        self.btn_theme = QPushButton("☾ / ☀")
        self.btn_theme.setToolTip("Thème clair / sombre")
        self.btn_theme.clicked.connect(self._toggle_theme)
        self.btn_settings = QPushButton("⚙ Réglages")
        self.btn_settings.clicked.connect(self._open_settings)
        for w in (self.llm_label, self.privacy_badge, self.btn_theme, self.btn_settings):
            header.addWidget(w)
        root.addLayout(header)

        # ---- folders card
        card = QFrame()
        card.setObjectName("card")
        grid = QGridLayout(card)
        self.src_edit = QLineEdit(self.config.library.source_directory)
        self.src_edit.setPlaceholderText(
            "Dossier contenant vos EPUB / PDF — glissez-déposez-le ici, ou cliquez sur Parcourir…"
        )
        self.dst_edit = QLineEdit(self.config.library.destination_directory)
        self.dst_edit.setPlaceholderText("Dossier de la bibliothèque organisée (ex. D:\\Bibliotheque)")
        b_src = QPushButton("Parcourir…")
        b_src.clicked.connect(lambda: self._browse(self.src_edit))
        b_dst = QPushButton("Parcourir…")
        b_dst.clicked.connect(lambda: self._browse(self.dst_edit))
        self.btn_analyze = QPushButton("Analyser  (F5)")
        self.btn_analyze.setObjectName("primary")
        self.btn_analyze.clicked.connect(self.start_analysis)
        self.btn_cancel = QPushButton("Annuler la tâche")
        self.btn_cancel.clicked.connect(self.runner.cancel)
        grid.addWidget(QLabel("📁 Dossier source"), 0, 0)
        grid.addWidget(self.src_edit, 0, 1)
        grid.addWidget(b_src, 0, 2)
        grid.addWidget(QLabel("📚 Bibliothèque"), 1, 0)
        grid.addWidget(self.dst_edit, 1, 1)
        grid.addWidget(b_dst, 1, 2)
        grid.addWidget(self.btn_analyze, 0, 3)
        grid.addWidget(self.btn_cancel, 1, 3)
        grid.setColumnStretch(1, 1)
        root.addWidget(card)

        # ---- summary + filters
        summary = QHBoxLayout()
        self.summary_label = QLabel(
            "Choisissez un dossier puis lancez l'analyse. Rien n'est modifié sans votre validation."
        )
        summary.addWidget(self.summary_label, 1)
        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)
        self.filter_buttons: dict[str, QPushButton] = {}
        for mode, label in (("all", "Tout afficher"), ("high", "✓ Haute"), ("review", "⚠ À vérifier"),
                            ("low", "? Inconnus"), ("duplicates", "⧉ Doublons"), ("errors", "✕ Erreurs"),
                            ("selected", "☑ Cochés")):  # fmt: skip
            b = QPushButton(label)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, m=mode: self._set_filter(m))
            self.filter_group.addButton(b)
            self.filter_buttons[mode] = b
            summary.addWidget(b)
        self.filter_buttons["all"].setChecked(True)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Rechercher (titre, auteur, fichier)…  Ctrl+F")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(280)
        self.search.textChanged.connect(self.proxy.set_text)
        summary.addWidget(self.search)
        root.addLayout(summary)

        # ---- tabs
        self.tabs = QTabWidget()
        # organisation tab
        self.table = QTableView()
        self.table.setModel(self.proxy)
        # Rows are sorted / filtered when the user asks (column header, filter buttons), never
        # while they are being reviewed: a validated book does not jump elsewhere in the list.
        self.proxy.setDynamicSortFilter(False)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(COL_CHECK, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(COL_CHECK, 32)
        for col, width in (
            (COL_STATE, 110),
            (COL_FILE, 220),
            (COL_TITLE, 230),
            (COL_AUTHOR, 170),
            (COL_GENRE, 130),
            (COL_CONF, 80),
        ):
            self.table.setColumnWidth(col, width)
        hh.setSectionResizeMode(COL_DEST, QHeaderView.ResizeMode.Stretch)
        self.table.selectionModel().currentRowChanged.connect(self._on_current_changed)
        self.table.doubleClicked.connect(lambda _: self.review.focus_edit())

        self.review = ReviewPanel(self.service.taxonomy)
        self.review.validate_requested.connect(self.validate_current)
        self.review.ignore_requested.connect(self.ignore_current)
        self.review.overrides_submitted.connect(self._on_overrides)
        self.review.author_renamed.connect(self._on_author_renamed)
        self.review.open_folder_requested.connect(self._open_folder)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.table)
        split.addWidget(self.review)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        split.setSizes([980, 420])
        self.tabs.addTab(split, "Organisation")

        self.library_view = LibraryView(
            self.service, self.runner, lambda: self.dst_edit.text().strip(), self._set_progress,
            lambda text: self.status.setText(text), self._update_buttons,
        )  # fmt: skip
        self.library_view.reorganize_requested.connect(self.reorganize_library)
        self.library_view.changed.connect(self._refresh_history)
        self.library_view.editor.open_folder_requested.connect(self._open_folder)
        self.tabs.addTab(self.library_view, "📚 Ma bibliothèque")
        self.tabs.currentChanged.connect(self._tab_changed)
        self.dst_edit.textChanged.connect(self._library_root_changed)

        self.dup_view = DuplicatesView()
        self.dup_view.resolution_changed.connect(self._on_duplicate_resolution)
        self.tabs.addTab(self.dup_view, "Doublons")

        self.history_view = HistoryView()
        self.history_view.undo_requested.connect(self.undo)
        self.history_view.refresh_requested.connect(self._refresh_history)
        self.tabs.addTab(self.history_view, "Historique")

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.tabs.addTab(self.log_view, "Journal")
        root.addWidget(self.tabs, 1)

        # ---- bottom bar
        bottom = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(360)
        self.progress.setValue(0)
        self.status = QLabel("Prêt")
        self.status.setObjectName("muted")
        b_check_high = QPushButton("Cocher la haute confiance")
        b_check_high.clicked.connect(lambda: self._bulk_select("high"))
        b_check_visible = QPushButton("Cocher l'affichage")
        b_check_visible.clicked.connect(lambda: self._bulk_select("visible"))
        b_uncheck = QPushButton("Tout décocher")
        b_uncheck.clicked.connect(lambda: self._bulk_select("none"))
        self.btn_apply = QPushButton("Appliquer 0 modification")
        self.btn_apply.setObjectName("primary")
        self.btn_apply.clicked.connect(self.apply)
        bottom.addWidget(self.progress)
        bottom.addWidget(self.status, 1)
        for b in (b_check_high, b_check_visible, b_uncheck, self.btn_apply):
            bottom.addWidget(b)
        self.bulk_buttons = [b_check_high, b_check_visible, b_uncheck]
        root.addLayout(bottom)
        self.setCentralWidget(central)

        # menu
        m = self.menuBar().addMenu("&Fichier")
        for text, slot, key in (("Choisir le dossier source…", lambda: self._browse(self.src_edit), "Ctrl+O"),
                                ("Exporter l'aperçu (CSV)…", self._export_csv, None),
                                ("Réglages…", self._open_settings, "Ctrl+,"),
                                ("Quitter", self.close, "Ctrl+Q")):  # fmt: skip
            a = QAction(text, self)
            a.triggered.connect(slot)
            if key:
                a.setShortcut(QKeySequence(key))
            m.addAction(a)
        v = self.menuBar().addMenu("&Bibliothèque")
        a = QAction("Auteurs unifiés…", self)
        a.triggered.connect(self._show_author_groups)
        v.addAction(a)
        h = self.menuBar().addMenu("&Aide")
        a = QAction("Raccourcis clavier", self)
        a.triggered.connect(self._show_shortcuts)
        h.addAction(a)

    def _install_log_handler(self) -> None:
        self._log_handler = QtLogHandler(logging.INFO)
        self._log_handler.emitter.message.connect(self._append_log)
        logging.getLogger(LOGGER_NAME).addHandler(self._log_handler)

    def _append_log(self, text: str, level: int) -> None:
        self.log_view.appendPlainText(text)
        if level >= logging.ERROR:
            self.status.setText(text.split("  ", 1)[-1][:160])

    def _install_shortcuts(self) -> None:
        def table_sc(key: str, fn: Any) -> None:
            sc = QShortcut(QKeySequence(key), self.table)
            sc.setContext(Qt.ShortcutContext.WidgetShortcut)
            sc.activated.connect(fn)

        table_sc("V", self.validate_current)
        table_sc("Return", self.validate_current)
        table_sc("I", self.ignore_current)
        table_sc("Delete", self.ignore_current)
        table_sc("Space", self.toggle_current)
        table_sc("E", self.review.focus_edit)
        table_sc("J", lambda: self._move_current(1))
        table_sc("K", lambda: self._move_current(-1))
        for key, fn in (("Ctrl+S", self._save_shortcut), ("Ctrl+F", self._focus_search), ("F5", self._refresh_shortcut),
                        ("Ctrl+1", lambda: self._set_filter("all")), ("Ctrl+2", lambda: self._set_filter("review")),
                        ("Ctrl+3", lambda: self._set_filter("low")), ("Ctrl+4", lambda: self._set_filter("duplicates"))):  # fmt: skip
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(fn)

    # ================================================================== helpers
    def _browse(self, edit: QLineEdit) -> None:
        d = QFileDialog.getExistingDirectory(
            self, "Choisir un dossier", edit.text() or os.path.expanduser("~")
        )
        if d:
            edit.setText(os.path.normpath(d))

    def _in_library(self) -> bool:
        return self.tabs.currentWidget() is self.library_view

    def _save_shortcut(self) -> None:
        (self.library_view.editor.submit if self._in_library() else self.review.submit)()

    def _refresh_shortcut(self) -> None:
        (self.library_view.load if self._in_library() else self.start_analysis)()

    def _focus_search(self) -> None:
        search = self.library_view.search if self._in_library() else self.search
        search.setFocus()
        search.selectAll()

    def _set_filter(self, mode: str) -> None:
        self.filter_buttons[mode].setChecked(True)
        self.proxy.set_mode(mode)
        self._select_first()

    def _select_first(self) -> None:
        if self.proxy.rowCount() > 0:
            self.table.setCurrentIndex(self.proxy.index(0, COL_TITLE))
        else:
            self.review.set_proposal(None)

    def _current_source_row(self) -> int:
        idx = self.table.currentIndex()
        if not idx.isValid():
            return -1
        return self.proxy.mapToSource(idx).row()

    def _move_current(self, delta: int) -> None:
        idx = self.table.currentIndex()
        row = (idx.row() if idx.isValid() else -1) + delta
        if 0 <= row < self.proxy.rowCount():
            self.table.setCurrentIndex(self.proxy.index(row, COL_TITLE))
            self.table.selectionModel().select(
                self.proxy.index(row, 0),
                QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
            )

    def _on_current_changed(self, current: QModelIndex, _previous: QModelIndex) -> None:
        if not current.isValid():
            self.review.set_proposal(None)
            return
        p = self.model.proposal(self.proxy.mapToSource(current).row())
        self.review.set_proposal(p, self.plan.destination if self.plan else "")

    def _update_privacy_badge(self) -> None:
        status = privacy_status(self.service.provider)
        if status == "local":
            self.privacy_badge.setText("● LOCAL ONLY")
            self.privacy_badge.setObjectName("badge")
            self.privacy_badge.setToolTip(
                "Aucune donnée ne quitte cet ordinateur (pas d'Internet, pas de télémétrie)."
            )
        else:
            self.privacy_badge.setText("● RÉSEAU LOCAL")
            self.privacy_badge.setObjectName("badgeWarn")
            self.privacy_badge.setToolTip(
                "Le modèle tourne sur une autre machine de votre réseau local (jamais Internet)."
            )
        self.privacy_badge.style().unpolish(self.privacy_badge)
        self.privacy_badge.style().polish(self.privacy_badge)
        p = self.service.provider
        if p is None:
            self.llm_label.setText("LLM : désactivé (métadonnées)")
        else:
            label = PROVIDERS.get(self.config.llm.provider, (self.config.llm.provider,))[0]
            self.llm_label.setText(f"LLM : {label} · {p.model or 'modèle par défaut'}")

    def _update_buttons(self) -> None:
        busy = self.runner.busy
        n = self.model.selected_count()
        self.btn_apply.setText(f"Appliquer {n} modification{'s' if n > 1 else ''}")
        self.btn_apply.setEnabled(not busy and n > 0)
        self.btn_analyze.setEnabled(not busy)
        self.btn_cancel.setEnabled(busy)
        self.btn_settings.setEnabled(not busy)
        for b in self.bulk_buttons:
            b.setEnabled(not busy and self.plan is not None)
        self.history_view.setEnabled(not busy)

    def _update_summary(self) -> None:
        if self.plan is None:
            return
        s = self.plan.stats()
        self.summary_label.setText(
            f"📚 <b>{s['total']:,}</b> livres &nbsp; ✓ {s['high']:,} haute confiance &nbsp; ⚠ {s['review']:,} à vérifier"
            f" &nbsp; ? {s['low']:,} inconnus &nbsp; ⧉ {s['duplicate_groups']:,} groupes de doublons"
            f" &nbsp; ✕ {s['errors']:,} erreurs".replace(",", "\u202f")
        )
        self._update_buttons()

    def _set_progress(self, done: int, total: int, message: str) -> None:
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(min(done, max(total, 1)))
        self.status.setText(message[:160])

    def _task_error(self, message: str) -> None:
        self._update_buttons()
        self.status.setText("Erreur")
        QMessageBox.critical(self, "Erreur", message)

    def _task_cancelled(self) -> None:
        self._update_buttons()
        self.status.setText("Tâche annulée — aucune modification en cours n'a été laissée à moitié.")
        self.progress.setValue(0)

    # ================================================================== analysis
    def start_analysis(self) -> None:
        if self.runner.busy:
            return
        src = self.src_edit.text().strip()
        dst = self.dst_edit.text().strip()
        if not src or not os.path.isdir(src):
            QMessageBox.warning(self, "Dossier source", "Choisissez un dossier source existant.")
            return
        if not dst:
            dst = os.path.join(os.path.dirname(os.path.abspath(src)), "Bibliotheque")
            self.dst_edit.setText(dst)
        self.config.library.source_directory = src
        self.config.library.destination_directory = dst
        self._save_config()
        self.status.setText("Analyse en cours…")

        def task(progress: Any, cancel: Any) -> tuple[AnalysisResult, Plan]:
            res = self.service.analyze(src, progress, cancel, library_root=dst)
            return res, self.service.build_plan(res, dst, src)

        self.runner.start(task, on_done=self._analysis_done, on_error=self._task_error,
                          on_progress=self._set_progress, on_cancel=self._task_cancelled)  # fmt: skip
        self._update_buttons()

    # ================================================================== library tab
    def _tab_changed(self, _index: int) -> None:
        if self.tabs.currentWidget() is self.library_view:
            self.library_view.ensure_loaded()

    def _library_root_changed(self, _text: str) -> None:
        self.library_view.stale = True
        self.library_view._update_root_label()

    def reorganize_library(self, root: str) -> None:
        """The whole library, with the current rules, in the Organisation tab (preview first)."""
        if self.runner.busy or not root or not os.path.isdir(root):
            return
        self.src_edit.setText(root)
        self.dst_edit.setText(root)
        self.tabs.setCurrentIndex(0)
        self.start_analysis()

    def _analysis_done(self, result: tuple[AnalysisResult, Plan]) -> None:
        self.analysis, plan = result
        self._show_plan(plan)
        self.dup_view.set_groups(self.analysis.duplicates, self.analysis.books)
        self.tabs.setTabText(self.tabs.indexOf(self.dup_view), f"Doublons ({len(self.analysis.duplicates)})")
        from epub_librarian.core.services import speed_summary

        msg = "Analyse terminée. " + speed_summary(self.analysis.stats)
        if self.analysis.llm_disabled_reason:
            msg += " ⚠ LLM indisponible : classement par métadonnées."
            QMessageBox.warning(self, "LLM indisponible",
                                "Le modèle local n'a pas répondu ; les livres ont été classés à partir de leurs "
                                f"métadonnées uniquement.\n\n{self.analysis.llm_disabled_reason}\n\n"
                                "Pour trouver la cause (GPU / mémoire vidéo ou format JSON) : "
                                "Réglages → Modèle local → « Diagnostic complet… ».\n"
                                "Les livres seront réanalysés avec le LLM au prochain lancement de l'analyse.")  # fmt: skip
        self.status.setText(msg)
        self._update_buttons()

    def _show_plan(
        self, plan: Plan, keep_selection: dict[str, bool] | None = None, current_path: str | None = None
    ) -> None:
        if keep_selection:
            for p in plan.proposals:
                if p.source_path in keep_selection and p.will_change:
                    p.selected = keep_selection[p.source_path]
        self.plan = plan
        if keep_selection is not None and self.model.update_proposals(plan.proposals, plan.destination):
            pass  # rebuilt preview: same rows, same order, sort and scroll kept
        else:
            self.model.set_proposals(plan.proposals, plan.destination)
            if keep_selection is None:  # new analysis: original order
                self.table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
            elif self.proxy.sortColumn() >= 0:  # keep the sort chosen by the user
                self.proxy.sort(self.proxy.sortColumn(), self.proxy.sortOrder())
        self._update_summary()
        if current_path and self._select_path(current_path):
            return
        self._select_first()

    def _select_path(self, source_path: str) -> bool:
        row = self.model.row_of(source_path)
        idx = self.proxy.mapFromSource(self.model.index(row, COL_TITLE)) if row >= 0 else QModelIndex()
        if not idx.isValid():
            return False
        self.table.setCurrentIndex(idx)
        self.table.selectionModel().select(
            idx, QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows
        )
        self.table.scrollTo(idx)
        # the row object was replaced by the rebuilt preview: show the new one
        self.review.set_proposal(self.model.proposal(row), self.plan.destination if self.plan else "")
        return True

    def _next_path(self) -> str | None:
        idx = self.table.currentIndex()
        nxt = self.proxy.index(idx.row() + 1, COL_TITLE) if idx.isValid() else QModelIndex()
        if not nxt.isValid():
            return None
        p = self.model.proposal(self.proxy.mapToSource(nxt).row())
        return p.source_path if p else None

    def _schedule_save(self) -> None:
        self._save_timer.start(700)

    def _flush_decisions(self) -> None:
        edited = self.model.take_edited()
        if edited:
            try:
                self.service.save_decisions(edited)
            except Exception as e:  # pragma: no cover - db issue shown in the journal
                log.error("Cannot save the review decisions: %s", e)

    def _rebuild_plan(self) -> None:
        self._flush_decisions()
        if self.analysis is None or self.plan is None:
            return
        keep = {p.source_path: p.selected for p in self.plan.proposals}
        row = self._current_source_row()
        current = self.model.proposal(row).source_path if row >= 0 and self.model.proposal(row) else None
        plan = self.service.build_plan(self.analysis, self.plan.destination, self.plan.source)
        # a freshly corrected book is selected if it is now high confidence
        self._show_plan(plan, keep, current)

    # ================================================================== review actions
    def validate_current(self) -> None:
        """Accept what is displayed. A low / medium confidence decision (or an edited one) is confirmed
        field by field, so the book gets its real destination instead of "A Trier"."""
        row = self._current_source_row()
        p = self.model.proposal(row)
        if p is None:
            return
        needs_confirmation = p.classification is not None and (
            p.level.value != "high" or p.action != ProposalAction.MOVE or self.review.has_unsaved_changes()
        ) and p.action not in (ProposalAction.DUPLICATE, ProposalAction.SKIP)  # fmt: skip
        next_path = self._next_path()  # computed before the preview is rebuilt
        if needs_confirmation:
            self.review.submit()  # -> _on_overrides: plan rebuilt, row re-selected and checked
        elif p.will_change:
            self.model.set_selected(row, True)
        self._update_buttons()
        if not (next_path and self._select_path(next_path)):
            self._move_current(1)

    def ignore_current(self) -> None:
        row = self._current_source_row()
        if row < 0:
            return
        self.model.set_selected(row, False)
        self._update_buttons()
        self._move_current(1)

    def toggle_current(self) -> None:
        for idx in self.table.selectionModel().selectedRows():
            row = self.proxy.mapToSource(idx).row()
            p = self.model.proposal(row)
            if p is not None:
                self.model.set_selected(row, not p.selected)
        self._update_buttons()

    def _bulk_select(self, how: str) -> None:
        if how == "none":
            for r in range(self.model.rowCount()):
                self.model.set_selected(r, False)
        elif how == "high":
            for r, p in enumerate(self.model.proposals):
                if p.level.value == "high" and p.action == ProposalAction.MOVE:
                    self.model.set_selected(r, True)
        else:
            for i in range(self.proxy.rowCount()):
                self.model.set_selected(self.proxy.mapToSource(self.proxy.index(i, 0)).row(), True)
        self._update_buttons()

    def _on_author_renamed(self, current: str, new: str) -> None:
        n = self.service.rename_author(current, new, self.analysis)
        self.status.setText(f"« {new} » sera utilisé pour toutes les orthographes de cet auteur ({n})")

    def _on_overrides(self, sha256: str, overrides: dict) -> None:
        if overrides:
            merged = dict(self.service.db.get_overrides(sha256))
            merged.update(overrides)
            self.service.set_overrides(sha256, merged)
            log.info("Classement confirmé manuellement : %s", overrides.get("title") or sha256[:8])
        self._rebuild_plan()
        p = None
        for r, q in enumerate(self.model.proposals):  # even if the active filter now hides it
            if q.sha256 == sha256 and q.will_change:
                self.model.set_selected(r, True)  # a confirmed book is validated
                p = p or q
        self._update_buttons()
        if p is not None and p.destination_path and self.plan is not None:
            self.status.setText(f"Validé : {os.path.relpath(p.destination_path, self.plan.destination)}")

    def _on_duplicate_resolution(self, group_id: int, resolution: str) -> None:
        self._rebuild_plan()
        self.status.setText(f"Doublons, groupe {group_id} : décision « {resolution} » appliquée à l'aperçu")

    def _open_folder(self, path: str) -> None:
        folder = os.path.dirname(path)
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])  # noqa: S603,S607
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    # ================================================================== apply / undo
    def apply(self) -> None:
        if self.plan is None or self.runner.busy:
            return
        self._flush_decisions()
        todo = self.plan.selected_changes()
        if not todo:
            return
        verb = "copier" if self.config.organization.mode == "copy" else "déplacer"
        dups = sum(1 for p in todo if p.action == ProposalAction.DUPLICATE)
        unsorted = sum(1 for p in todo if p.action == ProposalAction.UNSORTED)
        details = f"\n• dont {dups} vers « {self.config.organization.duplicates_folder} »" if dups else ""
        details += (
            f"\n• dont {unsorted} vers « {self.config.organization.unsorted_folder} »" if unsorted else ""
        )
        if self.config.metadata.write_on_apply:
            details += "\n• les métadonnées des livres rangés seront corrigées (titre, auteur, série, genre)"
        if self.config.safety.require_confirmation:
            answer = QMessageBox.question(
                self, "Confirmer",
                f"Vous allez {verb} {len(todo)} fichier(s) vers :\n{self.plan.destination}{details}\n\n"
                "Aucun fichier ne sera supprimé ni écrasé. Cette organisation pourra être annulée depuis l'onglet "
                "Historique.\n\nContinuer ?",
            )  # fmt: skip
            if answer != QMessageBox.StandardButton.Yes:
                return
        plan = self.plan

        def task(progress: Any, cancel: Any):
            return self.service.apply_plan(plan, todo, progress, cancel)

        self.runner.start(task, on_done=self._apply_done, on_error=self._task_error,
                          on_progress=self._set_progress, on_cancel=self._task_cancelled)  # fmt: skip
        self._update_buttons()

    def _apply_done(self, res: Any) -> None:
        self._refresh_history()
        self.library_view.stale = True
        text = f"{res.done} fichier(s) organisé(s)."
        if res.metadata_written:
            text += f"\n{res.metadata_written} fichier(s) avec métadonnées corrigées."
        if res.metadata_failed:
            text += f"\n{res.metadata_failed} métadonnée(s) non écrite(s) (fichiers laissés intacts, voir le Journal)."
        if res.failed:
            text += f"\n{res.failed} échec(s) — ces fichiers n'ont pas été touchés :\n" + "\n".join(
                f"• {os.path.basename(p)} : {e}" for p, e in res.errors[:10]
            )
        if res.skipped:
            text += f"\n{res.skipped} opération(s) non effectuée(s) (interruption)."
        QMessageBox.information(
            self, "Organisation terminée", text + "\n\nAnnulation possible depuis l'onglet Historique."
        )
        # The plan is now stale: analyse again (fast, thanks to the cache).
        self.plan = None
        self.model.set_proposals([], "")
        self._update_buttons()
        self.start_analysis()

    def undo(self, batch_id: int | None) -> None:
        if self.runner.busy:
            return
        batch = self.service.db.get_batch(batch_id) if batch_id else self.service.db.last_undoable_batch()
        if batch is None:
            QMessageBox.information(self, "Annuler", "Aucune organisation à annuler.")
            return
        if QMessageBox.question(
            self, "Annuler une organisation",
            f"Remettre les fichiers du lot {batch['id']} ({batch['created_at']}) à leur emplacement d'origine ?",
        ) != QMessageBox.StandardButton.Yes:  # fmt: skip
            return

        def task(progress: Any, cancel: Any):
            return self.service.undo(batch["id"], progress)

        self.runner.start(task, on_done=self._undo_done, on_error=self._task_error,
                          on_progress=self._set_progress, on_cancel=self._task_cancelled)  # fmt: skip
        self._update_buttons()

    def _undo_done(self, res: Any) -> None:
        self._refresh_history()
        self.library_view.stale = True
        if self.tabs.currentWidget() is self.library_view:
            QTimer.singleShot(0, self.library_view.ensure_loaded)
        self._update_buttons()
        text = f"{res.restored} fichier(s) restauré(s)."
        if res.failed:
            text += f"\n{res.failed} échec(s) :\n" + "\n".join(
                f"• {os.path.basename(p)} : {e}" for p, e in res.errors[:10]
            )
        QMessageBox.information(self, "Annulation terminée", text)
        if self.analysis is not None:
            self.start_analysis()

    def _refresh_history(self) -> None:
        try:
            self.history_view.set_batches(self.service.history())
        except Exception as e:  # pragma: no cover - db issue shown in the journal
            log.error("History unavailable: %s", e)

    # ================================================================== settings / theme
    def _save_config(self) -> None:
        try:
            save_config(self.config, self.config_path)
        except OSError as e:
            log.error("Cannot save configuration: %s", e)

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.config, self)
        if dlg.exec():
            new = dlg.result_config()
            new.library.source_directory = self.src_edit.text().strip()
            new.library.destination_directory = self.dst_edit.text().strip()
            self.config = new
            self.service.reconfigure(new)
            self.model.taxonomy = self.service.taxonomy
            self.review.taxonomy = self.service.taxonomy
            self.library_view.set_taxonomy(self.service.taxonomy)
            self._save_config()
            self._update_privacy_badge()
            if self.analysis is not None:
                self._rebuild_plan()

    def _toggle_theme(self) -> None:
        self.config.ui.theme = "light" if self.config.ui.theme == "dark" else "dark"
        app = QApplication.instance()
        if isinstance(app, QApplication):
            theme_mod.apply_theme(app, self.config.ui.theme)
        self.model.palette = theme_mod.colors(self.config.ui.theme)
        self._update_privacy_badge()
        self._save_config()

    def _export_csv(self) -> None:
        if self.plan is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Exporter l'aperçu", "apercu.csv", "CSV (*.csv)")
        if not path:
            return
        import csv

        with open(path, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh, delimiter=";")
            w.writerow(["coché", "action", "confiance", "niveau", "avant", "après", "notes"])
            for p in self.plan.proposals:
                w.writerow([int(p.selected), p.action.value, f"{p.confidence:.2f}", p.level.value, p.source_path,
                            p.destination_path or "", " | ".join(p.notes)])  # fmt: skip
        self.status.setText(f"Aperçu exporté : {path}")

    def _show_author_groups(self) -> None:
        if self.analysis is None:
            QMessageBox.information(self, "Auteurs", "Lancez d'abord une analyse.")
            return
        groups = [g for g in self.service.author_groups(self.analysis) if g.merged or g.user_choice]
        if not groups:
            text = "Aucune variante d'orthographe détectée."
        else:
            text = "\n\n".join(
                f"{g.canonical}{'  (choisi par vous)' if g.user_choice else ''}\n"
                + "\n".join(
                    f"   ← {v} ({n} livre{'s' if n > 1 else ''})" for v, n in g.variants.most_common()
                )
                for g in groups
            )
            text += ("\n\nPour changer le nom retenu : sélectionnez un livre, corrigez l'auteur et gardez "
                     "« Utiliser ce nom pour tous les livres de cet auteur » coché.")  # fmt: skip
        dlg = QMessageBox(self)
        dlg.setWindowTitle("Auteurs unifiés")
        dlg.setText(f"{len(groups)} auteur(s) écrit(s) de plusieurs façons, rangé(s) dans un seul dossier :")
        dlg.setDetailedText(text)
        dlg.setInformativeText(text[:1500] + ("…" if len(text) > 1500 else ""))
        dlg.exec()

    def _show_shortcuts(self) -> None:
        QMessageBox.information(
            self, "Raccourcis clavier",
            "Dans la liste :\n  V ou Entrée : valider et passer au suivant\n  I ou Suppr : ignorer\n"
            "  Espace : cocher / décocher la sélection\n  E : modifier (focus sur le titre)\n  J / K : suivant / précédent\n\n"
            "Partout :\n  Ctrl+S : enregistrer la modification\n  Ctrl+F : rechercher\n"
            "  F5 : analyser (Organisation) / actualiser (Ma bibliothèque)\n"
            "  Ctrl+1…4 : filtres (tout, à vérifier, inconnus, doublons)",
        )  # fmt: skip

    # ================================================================== drag & drop / close
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path:
                self.src_edit.setText(
                    os.path.normpath(path if os.path.isdir(path) else os.path.dirname(path))
                )
                event.acceptProposedAction()
                return

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        if self.runner.busy:
            if (
                QMessageBox.question(
                    self, "Tâche en cours", "Une tâche est en cours. L'interrompre et quitter ?"
                )
                != QMessageBox.StandardButton.Yes
            ):
                event.ignore()
                return
            self.runner.cancel()
            self.runner.wait(15000)
        self._flush_decisions()
        logging.getLogger(LOGGER_NAME).removeHandler(self._log_handler)
        self._save_config()
        event.accept()
