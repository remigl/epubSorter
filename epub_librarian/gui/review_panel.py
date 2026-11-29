"""Validation panel: cover, detected fields, confidence, proposed destination, quick actions."""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.core.models import Proposal
from epub_librarian.formats import read_cover
from epub_librarian.metadata.authors import canonical_author, display_name
from epub_librarian.metadata.series import format_series_number

FIELD_LABELS = {
    "title": "Titre", "authors": "Auteur", "type": "Type", "genre": "Genre",
    "series": "Série", "series_number": "Numéro de série", "language": "Langue",
}  # fmt: skip


class ReviewPanel(QFrame):
    validate_requested = Signal()
    ignore_requested = Signal()
    overrides_submitted = Signal(str, dict)  # sha256, overrides
    author_renamed = Signal(str, str)  # current name, new name (whole library)
    open_folder_requested = Signal(str)

    def __init__(self, taxonomy: Taxonomy, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.taxonomy = taxonomy
        self.proposal: Proposal | None = None
        self.setMinimumWidth(380)

        self.cover = QLabel("Aucune\ncouverture")
        self.cover.setObjectName("cover")
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setFixedSize(150, 220)

        self.file_label = QLabel("Sélectionnez un livre")
        self.file_label.setObjectName("muted")
        self.file_label.setWordWrap(True)
        self.conf_label = QLabel("")
        self.conf_label.setTextFormat(Qt.TextFormat.RichText)
        self.conf_label.setWordWrap(True)

        top = QHBoxLayout()
        top.addWidget(self.cover)
        side = QVBoxLayout()
        side.addWidget(self.file_label)
        side.addWidget(self.conf_label)
        side.addStretch(1)
        top.addLayout(side, 1)

        self.title_edit = QLineEdit()
        self.authors_edit = QLineEdit()
        self.authors_edit.setPlaceholderText("Prénom Nom ; Prénom Nom")
        self.author_everywhere = QCheckBox("Utiliser ce nom pour tous les livres de cet auteur")
        self.author_everywhere.setChecked(True)
        self.author_everywhere.setToolTip(
            "Toutes les orthographes de cet auteur (ex. Dostoevsky, Dostoïevski…) seront rangées sous ce nom."
        )
        self.series_edit = QLineEdit()
        self.number_edit = QLineEdit()
        self.number_edit.setPlaceholderText("ex. 1")
        self.number_edit.setMaximumWidth(80)
        self.type_combo = QComboBox()
        for tid in taxonomy.type_ids:
            self.type_combo.addItem(taxonomy.type_label(tid) or "Inconnu", tid)
        self.genre_combo = QComboBox()
        self.type_combo.currentIndexChanged.connect(self._fill_genres)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.addRow("Titre détecté :", self.title_edit)
        form.addRow("Auteur(s) :", self.authors_edit)
        form.addRow("", self.author_everywhere)
        series_row = QHBoxLayout()
        series_row.addWidget(self.series_edit, 1)
        series_row.addWidget(QLabel("Tome :"))
        series_row.addWidget(self.number_edit)
        form.addRow("Série :", series_row)
        form.addRow("Type :", self.type_combo)
        form.addRow("Genre :", self.genre_combo)

        self.dest_label = QLabel("")
        self.dest_label.setWordWrap(True)
        self.dest_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.name_label = QLabel("")
        self.name_label.setWordWrap(True)
        self.name_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.reason_label = QLabel("")
        self.reason_label.setWordWrap(True)
        self.reason_label.setObjectName("muted")
        self.notes_label = QLabel("")
        self.notes_label.setWordWrap(True)

        self.btn_validate = QPushButton("✓ Valider  (V)")
        self.btn_validate.setObjectName("primary")
        self.btn_save = QPushButton("Enregistrer et valider  (Ctrl+S)")
        self.btn_ignore = QPushButton("Ignorer  (I)")
        self.btn_open = QPushButton("Ouvrir le dossier")
        self.btn_validate.clicked.connect(self.validate_requested)
        self.btn_validate.setToolTip(
            "Accepte le classement affiché (avec vos modifications) et passe au livre suivant"
        )
        self.btn_ignore.clicked.connect(self.ignore_requested)
        self.btn_save.clicked.connect(self.submit)
        self.btn_open.clicked.connect(
            lambda: self.proposal and self.open_folder_requested.emit(self.proposal.source_path)
        )

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addLayout(form)
        lay.addWidget(_section("Destination proposée"))
        lay.addWidget(self.dest_label)
        lay.addWidget(_section("Nom"))
        lay.addWidget(self.name_label)
        lay.addWidget(self.notes_label)
        lay.addWidget(self.reason_label)
        lay.addStretch(1)
        row = QHBoxLayout()
        row.addWidget(self.btn_validate)
        row.addWidget(self.btn_ignore)
        lay.addLayout(row)
        row2 = QHBoxLayout()
        row2.addWidget(self.btn_save)
        row2.addWidget(self.btn_open)
        lay.addLayout(row2)
        for w in (self.title_edit, self.authors_edit, self.series_edit, self.number_edit):
            w.returnPressed.connect(self.submit)
        self.set_proposal(None)

    # ------------------------------------------------------------------
    def _fill_genres(self) -> None:
        tid = self.type_combo.currentData()
        current = self.genre_combo.currentData()
        self.genre_combo.blockSignals(True)
        self.genre_combo.clear()
        self.genre_combo.addItem("(aucun)", None)
        for gid in self.taxonomy.genre_ids(tid):
            folder = self.taxonomy.genre_folder(tid, gid)
            label = self.taxonomy.genre_label(tid, gid) or gid
            self.genre_combo.addItem(label if folder in (None, label) else f"{label}  →  {folder}", gid)
        idx = self.genre_combo.findData(current)
        self.genre_combo.setCurrentIndex(max(0, idx))
        self.genre_combo.blockSignals(False)

    def set_proposal(self, p: Proposal | None, destination_root: str = "") -> None:
        self.proposal = p
        enabled = p is not None and p.classification is not None
        for w in (self.title_edit, self.authors_edit, self.series_edit, self.number_edit, self.type_combo,
                  self.genre_combo, self.btn_save, self.btn_validate, self.btn_ignore, self.btn_open):  # fmt: skip
            w.setEnabled(enabled or w is self.btn_open and p is not None)
        if p is None:
            self.file_label.setText("Sélectionnez un livre dans la liste")
            self.cover.setPixmap(QPixmap())
            self.cover.setText("Aucune\ncouverture")
            for lab in (
                self.conf_label,
                self.dest_label,
                self.name_label,
                self.reason_label,
                self.notes_label,
            ):
                lab.setText("")
            return
        self.file_label.setText(p.source_path)
        self._load_cover(p.source_path)
        c = p.classification
        if c is None:
            self.conf_label.setText(f"<b>Illisible</b><br>{p.error or ''}")
            self.dest_label.setText("Le fichier restera à sa place.")
            self.name_label.setText("")
            self.reason_label.setText("")
            self.notes_label.setText("")
            return
        self.title_edit.setText(c.title or "")
        self.authors_edit.setText(" ; ".join(display_name(a) for a in c.authors))
        self.series_edit.setText(c.series or "")
        self.number_edit.setText(
            format_series_number(c.series_number, 1) if c.series_number is not None else ""
        )
        self.type_combo.blockSignals(True)
        self.type_combo.setCurrentIndex(max(0, self.type_combo.findData(c.book_type)))
        self.type_combo.blockSignals(False)
        self._fill_genres()
        self.genre_combo.setCurrentIndex(max(0, self.genre_combo.findData(c.genre)))

        rows = [f"<b style='font-size:15pt'>Confiance : {p.confidence:.0%}</b>"]
        for key in ("title", "authors", "genre", "series", "series_number"):
            if key in c.confidences and (key not in ("series", "series_number") or c.series):
                rows.append(f"{FIELD_LABELS[key]} : {c.confidences[key]:.0%}")
        level = f"niveau d'analyse {c.analysis_level}" + (" (LLM)" if c.llm_used else " (métadonnées)")
        rows.append(f"<span style='color:gray'>{level}{' · modifié' if c.user_edited else ''}</span>")
        self.conf_label.setText("<br>".join(rows))
        folder = os.path.join(*p.folder_parts) if p.folder_parts else "—"
        self.dest_label.setText(f"<b>{folder}</b>")
        self.name_label.setText(p.filename or "—")
        self.reason_label.setText(c.reason or "")
        self.notes_label.setText("<br>".join(f"• {n}" for n in p.notes))

    def _load_cover(self, path: str) -> None:
        data = read_cover(path)
        pix = QPixmap()
        if data and pix.loadFromData(data):
            self.cover.setText("")
            self.cover.setPixmap(
                pix.scaled(
                    self.cover.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        else:
            self.cover.setPixmap(QPixmap())
            self.cover.setText("Aucune\ncouverture")

    def focus_edit(self) -> None:
        self.title_edit.setFocus()
        self.title_edit.selectAll()

    def submit(self) -> None:
        """Save = the user confirms what is displayed (edited or not): every field becomes certain.

        The book is then organised with the displayed values, whatever the initial confidence
        ("A Trier" only applies to decisions the user has not looked at).
        """
        p = self.proposal
        if p is None or p.classification is None:
            return
        c = p.classification
        authors = [a.strip() for a in self.authors_edit.text().split(";") if a.strip()]
        canon = [canonical_author(a) or a for a in authors]
        if (
            canon != c.authors
            and self.author_everywhere.isChecked()
            and len(authors) == 1
            and len(c.authors) == 1
        ):
            self.author_renamed.emit(c.authors[0], authors[0])
        num_txt = self.number_edit.text().strip().replace(",", ".")
        try:
            num = float(num_txt) if num_txt else None
        except ValueError:
            num = c.series_number
        ov: dict[str, Any] = {
            "title": self.title_edit.text().strip() or None,
            "authors": authors,
            "series": self.series_edit.text().strip() or None,
            "series_number": num,
            "book_type": self.type_combo.currentData(),
            "genre": self.genre_combo.currentData(),
        }
        if not ov["series"]:
            ov["series_number"] = None
        self.overrides_submitted.emit(p.sha256, ov)

    def has_unsaved_changes(self) -> bool:
        p = self.proposal
        if p is None or p.classification is None:
            return False
        c = p.classification
        authors = [
            canonical_author(a.strip()) or a.strip() for a in self.authors_edit.text().split(";") if a.strip()
        ]
        return (
            (self.title_edit.text().strip() or None) != c.title
            or authors != c.authors
            or (self.series_edit.text().strip() or None) != c.series
            or self.type_combo.currentData() != c.book_type
            or self.genre_combo.currentData() != c.genre
        )


def _section(text: str) -> QLabel:
    lab = QLabel(text.upper())
    lab.setObjectName("muted")
    lab.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    return lab
