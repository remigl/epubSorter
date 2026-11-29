"""GUI smoke test (offscreen). Skipped when PySide6 is not installed."""

import os
import time

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from conftest import smart_responder  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from epub_librarian.config.settings import AppConfig  # noqa: E402
from epub_librarian.core.services import LibraryService  # noqa: E402
from epub_librarian.database.db import Database  # noqa: E402
from epub_librarian.demo import make_demo_library  # noqa: E402
from epub_librarian.llm.mock import MockProvider  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _wait(window, qapp, timeout=60):
    t0 = time.monotonic()
    while window.runner.busy and time.monotonic() - t0 < timeout:
        qapp.processEvents()
        time.sleep(0.01)
    for _ in range(20):
        qapp.processEvents()
    assert not window.runner.busy, "task did not finish"


def test_main_window_full_flow(qapp, tmp_path, monkeypatch):
    from epub_librarian.gui.main_window import MainWindow
    from epub_librarian.gui.settings_dialog import SettingsDialog
    from epub_librarian.gui.theme import apply_theme

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(
        QMessageBox, "critical", lambda *a, **k: pytest.fail(f"error dialog: {a[2] if len(a) > 2 else a}")
    )

    src, dst = tmp_path / "Livres", tmp_path / "Bib"
    make_demo_library(src)
    cfg = AppConfig()
    apply_theme(qapp, "dark")
    service = LibraryService(cfg, Database(tmp_path / "gui.sqlite3"), MockProvider(smart_responder))
    w = MainWindow(service, config_path=str(tmp_path / "cfg.yaml"))
    w.show()
    w.src_edit.setText(str(src))
    w.dst_edit.setText(str(dst))
    assert "LOCAL ONLY" in w.privacy_badge.text()

    w.start_analysis()
    _wait(w, qapp)
    assert w.plan is not None and w.model.rowCount() == 26
    assert w.proxy.rowCount() == 26
    assert "26" in w.summary_label.text()

    # filters and search
    w._set_filter("duplicates")
    assert w.proxy.rowCount() == 5  # Fondation x3 + Sapiens EPUB/PDF
    w._set_filter("all")
    w.search.setText("tolkien")
    assert w.proxy.rowCount() == 2
    w.search.setText("")

    # review panel: edit a book and validate it
    row = w.model.row_of(str(src / "polar.epub"))
    w.table.setCurrentIndex(w.proxy.mapFromSource(w.model.index(row, 3)))
    assert w.review.proposal.source_path.endswith("polar.epub")
    w.review.genre_combo.setCurrentIndex(w.review.genre_combo.findData("thriller"))
    w.review.submit()
    p = w.model.proposal(w.model.row_of(str(src / "polar.epub")))
    assert "Policier & Thriller" in p.folder_parts and p.selected and p.classification.genre == "thriller"

    # a LOW confidence book ("A Trier"): correcting + validating gives it its real destination
    row = w.model.row_of(str(src / "sans_titre.epub"))
    assert w.model.proposal(row).action.value == "unsorted"
    w.table.setCurrentIndex(w.proxy.mapFromSource(w.model.index(row, 3)))
    w.review.title_edit.setText("Le Crime de l'Orient-Express")
    w.review.authors_edit.setText("Agatha Christie")
    w.review.type_combo.setCurrentIndex(w.review.type_combo.findData("fiction"))
    w.review.genre_combo.setCurrentIndex(w.review.genre_combo.findData("crime"))
    w.validate_current()
    q = w.model.proposal(w.model.row_of(str(src / "sans_titre.epub")))
    assert q.action.value == "move" and q.selected
    assert (
        q.folder_parts == ["Policier & Thriller", "Agatha Christie"]
        and q.filename == "Le Crime de l'Orient-Express.epub"
    )
    # validating a LOW decision without editing accepts what is displayed
    row = w.model.row_of(str(src / "IMG_3847.epub"))
    if w.model.proposal(row).action.value == "unsorted":
        w.table.setCurrentIndex(w.proxy.mapFromSource(w.model.index(row, 3)))
        w.validate_current()
        assert w.model.proposal(w.model.row_of(str(src / "IMG_3847.epub"))).action.value == "move"

    # validating keeps the list as it is: same sort, same rows, the next book becomes current
    from PySide6.QtCore import Qt as _Qt

    from epub_librarian.gui.table_model import COL_CONF

    w.table.sortByColumn(COL_CONF, _Qt.SortOrder.AscendingOrder)

    def order():
        return [w.proxy.mapToSource(w.proxy.index(i, 0)).row() for i in range(w.proxy.rowCount())]

    before = order()
    i = next(
        i
        for i, r in enumerate(before[:-1])
        if not w.model.proposal(r).error
        and w.model.proposal(r).action.value in ("move", "unsorted")
        and w.model.proposal(r).level.value != "high"
    )
    w.table.setCurrentIndex(w.proxy.index(i, 3))
    w.validate_current()
    assert order() == before  # the validated book (confidence now 100 %) did not move
    assert w.table.currentIndex().row() == i + 1
    assert w.model.proposal(before[i]).classification.user_edited
    assert w.review.proposal.source_path == w.model.proposal(before[i + 1]).source_path
    w.table.sortByColumn(-1, _Qt.SortOrder.AscendingOrder)

    # rename an author for the whole library (all spellings)
    row = w.model.row_of(str(src / "Karamazov.epub"))
    w.table.setCurrentIndex(w.proxy.mapFromSource(w.model.index(row, 3)))
    assert w.review.author_everywhere.isChecked()
    w.review.authors_edit.setText("Fédor Dostoïevski")
    w.review.submit()
    for name in ("Karamazov.epub", "Crime et Châtiment.epub"):
        q = w.model.proposal(w.model.row_of(str(src / name)))
        assert q.folder_parts[-1] == "Fédor Dostoïevski"

    # checked / unchecked boxes are saved (restored at the next start)
    from PySide6.QtCore import Qt

    row = next(r for r, q in enumerate(w.model.proposals) if q.will_change and q.selected)
    w.model.setData(w.model.index(row, 0), Qt.CheckState.Unchecked.value, Qt.ItemDataRole.CheckStateRole)
    w._flush_decisions()
    assert False in service.db.get_decisions().values()

    # keyboard-like actions
    w.validate_current()
    w.ignore_current()
    w.toggle_current()

    # duplicates resolution
    w.dup_view.tree.setCurrentItem(w.dup_view.tree.topLevelItem(0))
    w.dup_view._resolve("keep_best")

    # settings dialog builds and returns a valid config
    dlg = SettingsDialog(w.config, w)
    new = dlg.result_config()
    assert new.confidence.automatic == cfg.confidence.automatic

    # apply then undo
    n = w.model.selected_count()
    assert n > 0
    w.apply()
    _wait(w, qapp)  # apply
    _wait(w, qapp)  # automatic re-analysis
    assert dst.exists() and any(dst.rglob("*.epub"))
    w._refresh_history()
    assert w.history_view.table.rowCount() >= 1
    w.undo(None)
    _wait(w, qapp)
    _wait(w, qapp)
    assert not [f for f in dst.rglob("*.epub") if ".epub-librarian" not in str(f)]

    w._toggle_theme()
    w.close()


def test_diagnostic_dialog(qapp, monkeypatch):
    from epub_librarian.classifier.taxonomy import Taxonomy
    from epub_librarian.config.settings import LLMSettings
    from epub_librarian.gui import diagnostic_dialog
    from epub_librarian.llm.diagnose import Check, DiagnosticReport

    def fake(settings, taxonomy, progress=None):
        progress(1, 6, "✓ Serveur local joignable")
        return DiagnosticReport(
            checks=[Check("Serveur local joignable", True, "ok")], recommended_structured="json"
        )

    monkeypatch.setattr(diagnostic_dialog, "diagnose", fake)
    dlg = diagnostic_dialog.DiagnosticDialog(LLMSettings(), Taxonomy())
    t0 = time.monotonic()
    while dlg.runner.busy and time.monotonic() - t0 < 10:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    assert dlg.recommended == "json" and dlg.btn_apply.isEnabled()
    assert "Serveur local joignable" in dlg.text.toPlainText()
    dlg.reject()


def _idle(w, qapp, timeout=60):
    """Until no task runs and the library tab has nothing queued."""
    t0 = time.monotonic()
    lv = w.library_view
    calm = 0
    while time.monotonic() - t0 < timeout:
        qapp.processEvents()
        if not w.runner.busy and not lv.pending and not lv.pending_renames and not lv._retry.isActive():
            calm += 1
            if calm > 40:  # idle for a while: nothing left to start (queued timers included)
                return
        else:
            calm = 0
        time.sleep(0.01)
    pytest.fail("the window did not become idle")


def test_library_tab(qapp, tmp_path, monkeypatch):
    from epub_librarian.core.models import ProposalAction
    from epub_librarian.gui.main_window import MainWindow

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(
        QMessageBox, "critical", lambda *a, **k: pytest.fail(f"error dialog: {a[2] if len(a) > 2 else a}")
    )
    src, dst = tmp_path / "Livres", tmp_path / "Bib"
    make_demo_library(src)
    service = LibraryService(AppConfig(), Database(tmp_path / "lib.sqlite3"), MockProvider(smart_responder))
    plan = service.preview(str(src), str(dst))
    for q in plan.proposals:
        q.selected = q.action == ProposalAction.MOVE
    service.apply_plan(plan)

    w = MainWindow(service, config_path=str(tmp_path / "cfg.yaml"))
    w.show()
    w.dst_edit.setText(str(dst))
    w.tabs.setCurrentWidget(w.library_view)
    _idle(w, qapp)
    lv = w.library_view
    assert lv.state is not None and lv.model.rowCount() == len(lv.state.analysis.books) > 10
    assert lv.tree.topLevelItem(0).childCount() >= 3  # genre folders

    # browse: a folder of the tree filters the list, the search too
    top = lv.tree.topLevelItem(0)
    imaginaire = next(top.child(i) for i in range(top.childCount()) if top.child(i).text(0) == "Imaginaire")
    lv.tree.setCurrentItem(imaginaire)
    assert 0 < lv.proxy.rowCount() < lv.model.rowCount()
    lv.tree.setCurrentItem(top)
    lv.search.setText("tolkien")
    assert lv.proxy.rowCount() >= 2
    lv.search.setText("")

    # correct a book: metadata written, file moved, the selection follows it
    i = next(i for i, r in enumerate(lv.model.rows)
             if r.cls and r.cls.title == "Le Petit Prince" and r.proposal.action == ProposalAction.NONE)  # fmt: skip
    old_path = lv.model.rows[i].path
    lv.table.selectRow(lv.proxy.mapFromSource(lv.model.index(i, 0)).row())
    ed = lv.editor
    assert len(ed.rows) == 1 and ed.title_edit.text() == "Le Petit Prince"
    ed.type_combo.setCurrentIndex(ed.type_combo.findData("fiction"))
    ed._type_chosen(ed.type_combo.currentIndex())
    ed.genre_combo.setCurrentIndex(ed.genre_combo.findData("literary"))
    ed._touch("genre")
    w._save_shortcut()  # Ctrl+S in the library tab
    _idle(w, qapp)
    moved = [r for r in lv.model.rows if r.cls and r.cls.title == "Le Petit Prince"]
    assert moved and moved[0].rel_dir.startswith("Littérature") and not os.path.exists(old_path)
    assert ed.rows and ed.rows[0].path == moved[0].path  # still selected after the move
    assert lv.model.state_text(moved[0]) == "✓ À sa place"

    # several books at once: only the touched field changes
    rows = [i for i, r in enumerate(lv.model.rows) if r.cls and "Tolkien" in " ".join(r.cls.authors)]
    sel = lv.table.selectionModel()
    sel.clearSelection()
    from PySide6.QtCore import QItemSelectionModel

    for i in rows:
        sel.select(lv.proxy.mapFromSource(lv.model.index(i, 0)),
                   QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)  # fmt: skip
    assert len(ed.rows) == len(rows) >= 2 and not ed.title_edit.isEnabled()
    ed.series_edit.setText("Le Seigneur des Anneaux")
    ed._touch("series")
    ed.submit()
    _idle(w, qapp)
    titles = {r.cls.title for r in lv.model.rows if r.cls and "Tolkien" in " ".join(r.cls.authors)}
    assert len(titles) >= 2  # titles kept

    # undo (History): back where it was
    w.undo(None)
    _idle(w, qapp)
    w.undo(None)
    _idle(w, qapp)
    assert os.path.exists(old_path)
    w.close()
