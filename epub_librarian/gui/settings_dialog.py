"""Settings: every rule of the configuration file, editable from the interface."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from epub_librarian.config.settings import AppConfig
from epub_librarian.core.errors import PrivacyError
from epub_librarian.llm.factory import PROVIDERS, create_provider


def _dspin(lo: float, hi: float, step: float, value: float, decimals: int = 2) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setSingleStep(step)
    s.setDecimals(decimals)
    s.setValue(value)
    return s


def _spin(lo: int, hi: int, value: int, special: str | None = None) -> QSpinBox:
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setValue(value)
    if special:
        s.setSpecialValueText(special)
    return s


def _check(text: str, value: bool) -> QCheckBox:
    c = QCheckBox(text)
    c.setChecked(value)
    return c


class SettingsDialog(QDialog):
    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Réglages")
        self.resize(640, 560)
        self.cfg = config.copy()
        tabs = QTabWidget()
        tabs.addTab(self._llm_tab(), "Modèle local")
        tabs.addTab(self._org_tab(), "Organisation")
        tabs.addTab(self._naming_tab(), "Nommage")
        tabs.addTab(self._confidence_tab(), "Confiance")
        tabs.addTab(self._analysis_tab(), "Analyse")
        tabs.addTab(self._safety_tab(), "Sécurité")
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(buttons)

    # ------------------------------------------------------------------ tabs
    def _llm_tab(self) -> QWidget:
        c = self.cfg.llm
        w = QWidget()
        f = QFormLayout(w)
        self.provider = QComboBox()
        for key, (label, _) in PROVIDERS.items():
            self.provider.addItem(label, key)
        self.provider.addItem("Aucun (métadonnées seulement)", "none")
        self.provider.setCurrentIndex(max(0, self.provider.findData(c.provider)))
        self.base_url = QLineEdit(c.base_url)
        self.base_url.setPlaceholderText("par défaut : http://127.0.0.1 (port du fournisseur)")
        self.model = QComboBox()
        self.model.setEditable(True)
        if c.model:
            self.model.addItem(c.model)
        self.model.setCurrentText(c.model)
        refresh = QPushButton("Rafraîchir la liste")
        refresh.clicked.connect(self._refresh_models)
        test = QPushButton("Tester la connexion")
        test.clicked.connect(self._test)
        diag = QPushButton("Diagnostic complet…")
        diag.setToolTip(
            "Identifie un plantage du GPU / du moteur ou un problème de sortie JSON, et recommande les réglages"
        )
        diag.clicked.connect(self._diagnose)
        self.structured = QComboBox()
        for key, label in (("schema", "Schéma JSON strict (recommandé)"), ("json", "JSON simple"),
                           ("off", "Désactivée (texte réparé)")):  # fmt: skip
            self.structured.addItem(label, key)
        self.structured.setCurrentIndex(max(0, self.structured.findData(c.structured_output)))
        mrow = QHBoxLayout()
        mrow.addWidget(self.model, 1)
        mrow.addWidget(refresh)
        self.temperature = _dspin(0, 2, 0.05, c.temperature)
        self.context = _spin(0, 131072, c.context, "Automatique (4096, fixe)")
        self.context.setSingleStep(1024)
        self.timeout = _dspin(5, 3600, 5, c.timeout, 0)
        self.concurrency = _spin(1, 16, c.concurrency)
        self.retries = _spin(0, 5, c.max_retries)
        self.allow_lan = _check("Autoriser un serveur sur le réseau local (jamais Internet)", c.allow_lan)
        f.addRow("Fournisseur :", self.provider)
        f.addRow("Adresse :", self.base_url)
        f.addRow("Modèle :", mrow)
        f.addRow("Température :", self.temperature)
        f.addRow("Contexte (tokens) :", self.context)
        f.addRow("Délai max. (s) :", self.timeout)
        f.addRow("Requêtes simultanées :", self.concurrency)
        f.addRow("Nouvelles tentatives :", self.retries)
        f.addRow("Sortie structurée :", self.structured)
        f.addRow("", self.allow_lan)
        buttons = QHBoxLayout()
        buttons.addWidget(test)
        buttons.addWidget(diag)
        buttons.addStretch(1)
        f.addRow("", buttons)
        note = QLabel(
            "Aucun livre ni aucune métadonnée ne quitte cet ordinateur : seules les adresses locales sont acceptées."
        )
        note.setWordWrap(True)
        note.setObjectName("muted")
        f.addRow(note)
        return w

    def _org_tab(self) -> QWidget:
        o = self.cfg.organization
        w = QWidget()
        f = QFormLayout(w)
        self.max_depth = _spin(1, 6, o.max_depth)
        self.g_type = _check("Niveau « Fiction / Non-Fiction » au-dessus des genres", o.group_by_type)
        self.g_genre = _check("Dossier par genre / sujet", o.group_by_genre)
        self.g_author = _check("Dossier par auteur", o.group_by_author)
        self.g_series = _check("Dossier par série (si la profondeur le permet)", o.group_by_series)
        self.unify = _check("Un seul dossier par auteur, quelle que soit l'orthographe (Dostoïevski / Dostoevsky…)",
                            o.unify_authors)  # fmt: skip
        self.min_genre = _spin(1, 100, o.min_books_per_genre)
        self.mode = QComboBox()
        self.mode.addItem("Déplacer les fichiers", "move")
        self.mode.addItem("Copier (les originaux restent en place)", "copy")
        self.mode.setCurrentIndex(max(0, self.mode.findData(o.mode)))
        self.unsorted = QLineEdit(o.unsorted_folder)
        self.dups = QLineEdit(o.duplicates_folder)
        self.unknown_author = QLineEdit(o.unknown_author)
        fmts = self.cfg.library.formats
        self.fmt_epub = _check("EPUB", "epub" in fmts)
        self.fmt_pdf = _check("PDF", "pdf" in fmts)
        frow = QHBoxLayout()
        frow.addWidget(self.fmt_epub)
        frow.addWidget(self.fmt_pdf)
        frow.addStretch(1)
        f.addRow("Formats analysés :", frow)
        self.genre_folders = QComboBox()
        self.genre_folders.addItem("Simplifiés (~15 dossiers : Imaginaire, Policier & Thriller…)", "simple")
        self.genre_folders.addItem(
            "Détaillés (~30 dossiers : Fantasy, Science-Fiction, Policier, Thriller…)", "detailed"
        )
        self.genre_folders.setCurrentIndex(max(0, self.genre_folders.findData(o.genre_folders)))
        self.author_consistency = _check(
            "Aligner un livre isolé sur le genre de presque tous les autres livres de son auteur",
            o.author_genre_consistency,
        )
        f.addRow("Dossiers de genre :", self.genre_folders)
        f.addRow("", self.author_consistency)
        f.addRow("Profondeur maximale :", self.max_depth)
        for cb in (self.g_type, self.g_genre, self.g_author, self.g_series, self.unify):
            f.addRow("", cb)
        f.addRow("Livres min. par genre :", self.min_genre)
        f.addRow("Mode :", self.mode)
        f.addRow("Dossier « à trier » :", self.unsorted)
        f.addRow("Dossier des doublons :", self.dups)
        f.addRow("Auteur inconnu :", self.unknown_author)
        return w

    def _naming_tab(self) -> QWidget:
        n = self.cfg.naming
        w = QWidget()
        f = QFormLayout(w)
        self.template = QLineEdit(n.template)
        self.series_template = QLineEdit(n.series_template)
        self.series_folder_template = QLineEdit(n.series_folder_template)
        self.padding = _spin(1, 4, n.number_padding)
        self.max_authors = _spin(1, 10, n.max_authors)
        self.max_name = _spin(40, 240, n.max_filename_length)
        self.max_path = _spin(0, 4000, n.max_path_length, "Illimité")
        self.author_format = QComboBox()
        self.author_format.addItem("Prénom Nom (Fiodor Dostoïevski)", "first_last")
        self.author_format.addItem("Nom, Prénom (Dostoïevski, Fiodor)", "last_first")
        self.author_format.setCurrentIndex(max(0, self.author_format.findData(n.author_format)))
        f.addRow("Nom des auteurs :", self.author_format)
        f.addRow("Livre :", self.template)
        f.addRow("Livre d'une série :", self.series_template)
        f.addRow("Dans un dossier de série :", self.series_folder_template)
        f.addRow("Chiffres du numéro :", self.padding)
        f.addRow("Auteurs max. dans le nom :", self.max_authors)
        f.addRow("Longueur max. du nom :", self.max_name)
        f.addRow("Longueur max. du chemin :", self.max_path)
        help_ = QLabel("Jetons : {author} {title} {subtitle} {series} {series_number} {language}. "
                       "Les caractères interdits par Windows sont remplacés automatiquement.")  # fmt: skip
        help_.setWordWrap(True)
        help_.setObjectName("muted")
        f.addRow(help_)
        return w

    def _confidence_tab(self) -> QWidget:
        c = self.cfg.confidence
        w = QWidget()
        f = QFormLayout(w)
        self.auto = _dspin(0.5, 1, 0.01, c.automatic)
        self.review = _dspin(0, 1, 0.01, c.review)
        self.series_thr = _dspin(0, 1, 0.01, c.series)
        self.series_num = _dspin(0, 1, 0.01, c.series_number)
        self.pre_high = _check("Pré-cocher les décisions de haute confiance", c.preselect_high)
        self.pre_review = _check("Pré-cocher les décisions « à vérifier »", c.preselect_review)
        self.pre_low = _check("Pré-cocher le déplacement des inconnus vers « A Trier »", c.preselect_low)
        f.addRow("Haute confiance ≥", self.auto)
        f.addRow("À vérifier ≥", self.review)
        f.addRow("Série utilisée si ≥", self.series_thr)
        f.addRow("Numéro de tome utilisé si ≥", self.series_num)
        for cb in (self.pre_high, self.pre_review, self.pre_low):
            f.addRow("", cb)
        return w

    def _analysis_tab(self) -> QWidget:
        a = self.cfg.analysis
        w = QWidget()
        f = QFormLayout(w)
        self.lvl2 = _check(
            "Niveau 2 : extraits du livre si les métadonnées ne suffisent pas", a.level2_enabled
        )
        self.lvl3 = _check(
            "Niveau 3 : lecture complète (notes) si la confiance reste faible", a.level3_enabled
        )
        self.skip = _check(
            "Ne pas appeler le LLM quand les métadonnées sont concluantes",
            a.skip_llm_when_metadata_sufficient,
        )
        self.sample_chars = _spin(1000, 40000, a.sample_chars)
        self.sample_chars.setSingleStep(1000)
        self.chunks = _spin(1, 30, a.level3_max_chunks)
        self.trust = _dspin(0.1, 1, 0.05, a.llm_trust)
        self.workers = _spin(0, 64, a.workers, "Automatique")
        for cb in (self.lvl2, self.lvl3, self.skip):
            f.addRow("", cb)
        f.addRow("Taille des extraits (caractères) :", self.sample_chars)
        f.addRow("Extraits max. (niveau 3) :", self.chunks)
        f.addRow("Confiance accordée au LLM :", self.trust)
        f.addRow("Threads de lecture :", self.workers)
        return w

    def _safety_tab(self) -> QWidget:
        s = self.cfg.safety
        w = QWidget()
        f = QFormLayout(w)
        never = _check("Ne jamais supprimer de livre (non désactivable)", True)
        never.setEnabled(False)
        self.confirm = _check("Demander confirmation avant d'appliquer", s.require_confirmation)
        self.backup = _check("Journal de secours dans la bibliothèque (.epub-librarian)", s.create_backup_log)
        self.verify = _check("Vérifier les fichiers après déplacement", s.verify_hash_after_move)
        self.write_meta = _check(
            "Corriger les métadonnées dans les fichiers rangés (titre, auteur, série, genre, ISBN) — annulable",
            self.cfg.metadata.write_on_apply,
        )
        self.genre_subject = _check(
            "Ajouter le genre aux sujets / mots-clés", self.cfg.metadata.add_genre_subject
        )
        for cb in (never, self.confirm, self.backup, self.verify, self.write_meta, self.genre_subject):
            f.addRow("", cb)
        return w

    # ------------------------------------------------------------------ LLM helpers
    def _current_llm_config(self) -> AppConfig:
        cfg = self.cfg.copy()
        cfg.llm.provider = self.provider.currentData()
        cfg.llm.base_url = self.base_url.text().strip()
        cfg.llm.model = self.model.currentText().strip()
        cfg.llm.timeout = 20
        cfg.llm.allow_lan = self.allow_lan.isChecked()
        cfg.llm.structured_output = self.structured.currentData()
        return cfg

    def _refresh_models(self) -> None:
        provider = create_provider(self._current_llm_config().llm)
        if provider is None:
            return
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            models = provider.list_models()
        except PrivacyError as e:
            QMessageBox.warning(self, "Adresse refusée", str(e))
            return
        except Exception as e:
            QMessageBox.warning(self, "Serveur injoignable", f"Le serveur local ne répond pas.\n\n{e}")
            return
        finally:
            QGuiApplication.restoreOverrideCursor()
        current = self.model.currentText()
        self.model.clear()
        self.model.addItems(models)
        self.model.setCurrentText(current if current in models or not models else models[0])

    def _diagnose(self) -> None:
        from epub_librarian.classifier.taxonomy import Taxonomy
        from epub_librarian.gui.diagnostic_dialog import DiagnosticDialog

        cfg = self._current_llm_config()
        cfg.llm.timeout = max(self.timeout.value(), 120)
        cfg.llm.structured_output = self.structured.currentData()
        dlg = DiagnosticDialog(cfg.llm, Taxonomy.from_config(cfg.taxonomy), self)
        if dlg.exec() and dlg.recommended:
            self.structured.setCurrentIndex(max(0, self.structured.findData(dlg.recommended)))

    def _test(self) -> None:
        provider = create_provider(self._current_llm_config().llm)
        if provider is None:
            QMessageBox.information(
                self, "LLM désactivé", "Le classement utilisera uniquement les métadonnées."
            )
            return
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            raw = provider.analyze('Réponds uniquement {"ok": true} en JSON.', schema={"type": "object"})
            QMessageBox.information(
                self, "Connexion réussie", f"Modèle : {provider.model}\nRéponse : {raw[:200]}"
            )
        except Exception as e:
            QMessageBox.warning(self, "Échec", str(e))
        finally:
            QGuiApplication.restoreOverrideCursor()

    # ------------------------------------------------------------------ result
    def result_config(self) -> AppConfig:
        c = self.cfg.copy()
        c.llm.provider = self.provider.currentData()
        c.llm.base_url = self.base_url.text().strip()
        c.llm.model = self.model.currentText().strip()
        c.llm.temperature = self.temperature.value()
        c.llm.context = self.context.value()
        c.llm.timeout = self.timeout.value()
        c.llm.concurrency = self.concurrency.value()
        c.llm.max_retries = self.retries.value()
        c.llm.allow_lan = self.allow_lan.isChecked()
        c.llm.structured_output = self.structured.currentData()
        c.library.formats = [
            f for f, cb in (("epub", self.fmt_epub), ("pdf", self.fmt_pdf)) if cb.isChecked()
        ]
        o = c.organization
        o.max_depth = self.max_depth.value()
        o.group_by_type, o.group_by_genre = self.g_type.isChecked(), self.g_genre.isChecked()
        o.group_by_author, o.group_by_series = self.g_author.isChecked(), self.g_series.isChecked()
        o.min_books_per_genre = self.min_genre.value()
        o.unify_authors = self.unify.isChecked()
        o.genre_folders = self.genre_folders.currentData()
        o.author_genre_consistency = self.author_consistency.isChecked()
        o.mode = self.mode.currentData()
        o.unsorted_folder = self.unsorted.text().strip() or "A Trier"
        o.duplicates_folder = self.dups.text().strip() or "Doublons"
        o.unknown_author = self.unknown_author.text().strip() or "Auteur inconnu"
        n = c.naming
        n.template = self.template.text().strip() or "{title}"
        n.series_template = self.series_template.text().strip() or n.template
        n.series_folder_template = self.series_folder_template.text().strip() or "{title}"
        n.number_padding, n.max_authors = self.padding.value(), self.max_authors.value()
        n.max_filename_length, n.max_path_length = self.max_name.value(), self.max_path.value()
        n.author_format = self.author_format.currentData()
        k = c.confidence
        k.automatic, k.review = self.auto.value(), self.review.value()
        k.series, k.series_number = self.series_thr.value(), self.series_num.value()
        k.preselect_high, k.preselect_review = self.pre_high.isChecked(), self.pre_review.isChecked()
        k.preselect_low = self.pre_low.isChecked()
        a = c.analysis
        a.level2_enabled, a.level3_enabled = self.lvl2.isChecked(), self.lvl3.isChecked()
        a.skip_llm_when_metadata_sufficient = self.skip.isChecked()
        a.sample_chars, a.level3_max_chunks = self.sample_chars.value(), self.chunks.value()
        a.llm_trust, a.workers = self.trust.value(), self.workers.value()
        s = c.safety
        s.require_confirmation, s.create_backup_log = self.confirm.isChecked(), self.backup.isChecked()
        s.verify_hash_after_move = self.verify.isChecked()
        c.metadata.write_on_apply = self.write_meta.isChecked()
        c.metadata.add_genre_subject = self.genre_subject.isChecked()
        c.validate()
        return c
