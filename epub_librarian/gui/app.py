"""GUI entry point (``epub-librarian-gui`` / EPUBLibrarian.exe)."""

from __future__ import annotations

import logging
import os
import sys


def main(argv: list[str] | None = None) -> int:
    try:
        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import QApplication, QMessageBox
    except ImportError:  # pragma: no cover
        print(
            "PySide6 n'est pas installé : pip install 'epub-librarian[gui]'  (ou utilisez la CLI)",
            file=sys.stderr,
        )
        return 1

    from epub_librarian import APP_NAME
    from epub_librarian.config.settings import load_config
    from epub_librarian.core.logging_setup import setup_logging
    from epub_librarian.core.paths import logs_dir, resource_path
    from epub_librarian.core.services import LibraryService
    from epub_librarian.gui.main_window import MainWindow
    from epub_librarian.gui.theme import apply_theme

    setup_logging(
        logging.INFO, logs_dir(), console=sys.stderr is not None and not getattr(sys, "frozen", False)
    )
    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("EPUBLibrarian")
    icon = resource_path("icon.png")
    if icon:
        app.setWindowIcon(QIcon(str(icon)))
    config = load_config()
    apply_theme(app, config.ui.theme)
    try:
        service = LibraryService(config)
    except Exception as e:  # pragma: no cover - e.g. unreadable database
        QMessageBox.critical(None, APP_NAME, f"Impossible de démarrer : {e}")
        return 1
    window = MainWindow(service)
    window.show()
    if os.environ.get("EPUB_LIBRARIAN_SMOKE_TEST"):
        # Used by the build pipeline to check that the frozen executable starts.
        from PySide6.QtCore import QTimer

        QTimer.singleShot(2000, app.quit)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
