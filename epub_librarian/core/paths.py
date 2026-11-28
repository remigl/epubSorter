"""Per-user application directories (config, database, logs). Never inside the library."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from epub_librarian import APP_ID


def app_data_dir() -> Path:
    override = os.environ.get("EPUB_LIBRARIAN_HOME")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / APP_ID
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_ID
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "epub-librarian"
    base.mkdir(parents=True, exist_ok=True)
    return base


def default_config_path() -> Path:
    return app_data_dir() / "config.yaml"


def default_database_path() -> Path:
    return app_data_dir() / "library.sqlite3"


def logs_dir() -> Path:
    d = app_data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def resource_path(name: str) -> Path | None:
    """Find a bundled resource (works from source, pip install and PyInstaller)."""
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "resources" / name)
    here = Path(__file__).resolve()
    candidates.append(here.parent.parent / "resources" / name)  # package resources
    candidates.append(here.parent.parent.parent / "resources" / name)  # repo resources/
    for c in candidates:
        if c.exists():
            return c
    return None
