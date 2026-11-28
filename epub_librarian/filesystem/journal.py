"""Append-only JSONL journal stored in the library (``.epub-librarian/journal``).

It duplicates the SQLite journal so that an organisation can be undone even if the
application database was lost. Every line is flushed and fsync-ed.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any

from epub_librarian.core.scanner import INTERNAL_DIR


class JsonlJournal:
    def __init__(self, library_root: str, batch_id: int) -> None:
        self.dir = os.path.join(library_root, INTERNAL_DIR, "journal")
        os.makedirs(self.dir, exist_ok=True)
        self.path = os.path.join(self.dir, f"batch-{batch_id:05d}.jsonl")
        self._fh = open(self.path, "a", encoding="utf-8")

    def write(self, **record: Any) -> None:
        record.setdefault("ts", datetime.now().isoformat(timespec="seconds"))
        self._fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._fh.flush()
        try:
            os.fsync(self._fh.fileno())
        except OSError:
            pass

    def close(self) -> None:
        self._fh.close()

    def __enter__(self) -> "JsonlJournal":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def read_journal(path: str) -> list[dict[str, Any]]:
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return out
