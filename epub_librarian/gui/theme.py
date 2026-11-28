"""Light / dark themes (Fusion + palette + a small stylesheet)."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

ACCENT = "#4f7cff"

COLORS = {
    "dark": {
        "window": "#1e1f24", "base": "#16171b", "alt": "#23252b", "text": "#e6e6e9", "muted": "#9a9ca6",
        "button": "#2a2c33", "border": "#353842", "highlight": ACCENT, "ok": "#3ecf8e", "warn": "#f5a524",
        "bad": "#f3546a", "badge": "#1c3b2d",
    },
    "light": {
        "window": "#f5f6f8", "base": "#ffffff", "alt": "#f0f1f4", "text": "#1d1f24", "muted": "#6a6f7b",
        "button": "#ffffff", "border": "#d8dbe2", "highlight": ACCENT, "ok": "#1f9d63", "warn": "#c77c00",
        "bad": "#d12d47", "badge": "#e3f6ec",
    },
}  # fmt: skip


def colors(theme: str) -> dict[str, str]:
    return COLORS.get(theme, COLORS["dark"])


def apply_theme(app: QApplication, theme: str) -> None:
    c = colors(theme)
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(c["window"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(c["base"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(c["alt"]))
    pal.setColor(QPalette.ColorRole.Text, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(c["button"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(c["highlight"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(c["alt"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(c["muted"]))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(c["muted"]))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(c["muted"]))
    app.setPalette(pal)
    app.setStyleSheet(
        f"""
        QWidget {{ font-size: 10pt; }}
        QPushButton {{ border: 1px solid {c["border"]}; border-radius: 6px; padding: 6px 12px; background: {c["button"]}; }}
        QPushButton:hover {{ border-color: {c["highlight"]}; }}
        QPushButton:checked {{ background: {c["highlight"]}; color: white; border-color: {c["highlight"]}; }}
        QPushButton:disabled {{ color: {c["muted"]}; }}
        QPushButton#primary {{ background: {c["highlight"]}; color: white; border: none; font-weight: 600; padding: 8px 18px; }}
        QPushButton#primary:disabled {{ background: {c["border"]}; color: {c["muted"]}; }}
        QPushButton#danger {{ color: {c["bad"]}; }}
        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {{
            border: 1px solid {c["border"]}; border-radius: 6px; padding: 4px 6px; background: {c["base"]}; }}
        QTableView, QTreeWidget, QTableWidget {{ border: 1px solid {c["border"]}; border-radius: 6px;
            gridline-color: {c["border"]}; selection-background-color: {c["highlight"]}; }}
        QHeaderView::section {{ background: {c["alt"]}; border: none; border-bottom: 1px solid {c["border"]}; padding: 5px; }}
        QTabWidget::pane {{ border: none; }}
        QTabBar::tab {{ padding: 7px 14px; border: none; color: {c["muted"]}; }}
        QTabBar::tab:selected {{ color: {c["text"]}; border-bottom: 2px solid {c["highlight"]}; }}
        QProgressBar {{ border: 1px solid {c["border"]}; border-radius: 6px; text-align: center; height: 16px; }}
        QProgressBar::chunk {{ background: {c["highlight"]}; border-radius: 5px; }}
        QLabel#title {{ font-size: 16pt; font-weight: 700; }}
        QLabel#muted {{ color: {c["muted"]}; }}
        QLabel#badge {{ color: {c["ok"]}; background: {c["badge"]}; border-radius: 9px; padding: 3px 10px; font-weight: 600; }}
        QLabel#badgeWarn {{ color: {c["warn"]}; border: 1px solid {c["warn"]}; border-radius: 9px; padding: 2px 10px; font-weight: 600; }}
        QFrame#card {{ background: {c["alt"]}; border: 1px solid {c["border"]}; border-radius: 10px; }}
        QLabel#cover {{ background: {c["base"]}; border: 1px solid {c["border"]}; border-radius: 6px; }}
        QSplitter::handle {{ background: transparent; }}
        """
    )
