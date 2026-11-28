"""Readable logs: ``INFO  Scanning 2,483 EPUB files``."""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

LOGGER_NAME = "epub_librarian"


class _LevelFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        level = {"WARNING": "WARN", "CRITICAL": "FATAL"}.get(record.levelname, record.levelname)
        record.short_level = f"{level:<5}"
        return super().format(record)


def get_logger(name: str | None = None) -> logging.Logger:
    return logging.getLogger(LOGGER_NAME if not name else f"{LOGGER_NAME}.{name}")


def setup_logging(
    level: int = logging.INFO, log_dir: Path | None = None, console: bool = True
) -> logging.Logger:
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.DEBUG)
    for h in list(logger.handlers):
        if getattr(h, "_epub_librarian", False):
            logger.removeHandler(h)
    if console:
        sh = logging.StreamHandler()
        sh.setLevel(level)
        sh.setFormatter(_LevelFormatter("%(short_level)s %(message)s"))
        sh._epub_librarian = True  # type: ignore[attr-defined]
        logger.addHandler(sh)
    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(
            log_dir / "epub-librarian.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8"
        )
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(_LevelFormatter("%(asctime)s %(short_level)s %(message)s", "%Y-%m-%d %H:%M:%S"))
        fh._epub_librarian = True  # type: ignore[attr-defined]
        logger.addHandler(fh)
    if not console and log_dir is None:
        nh = logging.NullHandler()
        nh._epub_librarian = True  # type: ignore[attr-defined]
        logger.addHandler(nh)
    logger.propagate = False
    return logger
