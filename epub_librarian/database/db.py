"""SQLite storage: cache of extractions / analyses, operation journal for undo, settings."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from epub_librarian.core.models import Classification, EpubMetadata, OperationRecord

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_info (version INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS files (
    path        TEXT PRIMARY KEY,
    sha256      TEXT NOT NULL,
    size        INTEGER NOT NULL,
    mtime_ns    INTEGER NOT NULL,
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL,
    present     INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_files_sha ON files(sha256);

CREATE TABLE IF NOT EXISTS books (
    sha256              TEXT PRIMARY KEY,
    metadata_json       TEXT,
    error               TEXT,
    title               TEXT,
    authors_json        TEXT,
    isbn                TEXT,
    language            TEXT,
    extractor_version   INTEGER,
    extracted_at        TEXT,
    classification_json TEXT,
    classifier_key      TEXT,
    classified_at       TEXT,
    overrides_json      TEXT
);
CREATE INDEX IF NOT EXISTS idx_books_isbn ON books(isbn);

CREATE TABLE IF NOT EXISTS authors (
    key            TEXT PRIMARY KEY,
    canonical      TEXT NOT NULL,
    variants_json  TEXT NOT NULL DEFAULT '[]',
    user_override  TEXT
);

CREATE TABLE IF NOT EXISTS series (
    key         TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    author_key  TEXT
);

CREATE TABLE IF NOT EXISTS analysis (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256        TEXT NOT NULL,
    level         INTEGER NOT NULL,
    model         TEXT NOT NULL,
    prompt_hash   TEXT NOT NULL,
    response_json TEXT NOT NULL,
    duration      REAL,
    created_at    TEXT NOT NULL,
    UNIQUE (sha256, level, model, prompt_hash)
);

CREATE TABLE IF NOT EXISTS batches (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at   TEXT NOT NULL,
    kind         TEXT NOT NULL,
    status       TEXT NOT NULL,
    description  TEXT,
    source       TEXT,
    destination  TEXT,
    mode         TEXT
);

CREATE TABLE IF NOT EXISTS operations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id    INTEGER NOT NULL REFERENCES batches(id),
    op          TEXT NOT NULL,
    src         TEXT NOT NULL,
    dst         TEXT NOT NULL,
    sha256      TEXT,
    size        INTEGER,
    status      TEXT NOT NULL,
    error       TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ops_batch ON operations(batch_id);
CREATE INDEX IF NOT EXISTS idx_ops_status ON operations(status);

CREATE TABLE IF NOT EXISTS created_dirs (
    batch_id  INTEGER NOT NULL,
    path      TEXT NOT NULL,
    PRIMARY KEY (batch_id, path)
);

CREATE TABLE IF NOT EXISTS metadata_backups (
    op_id          INTEGER PRIMARY KEY,
    format         TEXT NOT NULL,
    backup         BLOB,
    backup_name    TEXT,
    original_size  INTEGER NOT NULL,
    original_sha   TEXT NOT NULL,
    new_sha        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
    key         TEXT PRIMARY KEY,   -- "<sha256>:<action>"
    selected    INTEGER NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key    TEXT PRIMARY KEY,
    value  TEXT
);

CREATE TABLE IF NOT EXISTS embeddings (
    sha256     TEXT NOT NULL,
    model      TEXT NOT NULL,
    text_hash  TEXT NOT NULL,
    vector     BLOB NOT NULL,
    PRIMARY KEY (sha256, model)
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


class Database:
    """Thread-safe wrapper (one connection, one lock). WAL mode for crash safety."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
            # NORMAL is corruption-safe in WAL mode; moves are additionally journaled to an fsync-ed JSONL file.
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)
            row = self._conn.execute("SELECT version FROM schema_info").fetchone()
            if row is None:
                self._conn.execute("INSERT INTO schema_info(version) VALUES (?)", (SCHEMA_VERSION,))
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

    def _one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def _all(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    # ------------------------------------------------------------------ files
    def get_file(self, path: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM files WHERE path = ?", (path,))

    def upsert_file(self, path: str, sha256: str, size: int, mtime_ns: int) -> None:
        ts = now_iso()
        with self.tx() as c:
            c.execute(
                """INSERT INTO files(path, sha256, size, mtime_ns, first_seen, last_seen, present)
                   VALUES (?, ?, ?, ?, ?, ?, 1)
                   ON CONFLICT(path) DO UPDATE SET sha256=excluded.sha256, size=excluded.size,
                   mtime_ns=excluded.mtime_ns, last_seen=excluded.last_seen, present=1""",
                (path, sha256, size, mtime_ns, ts, ts),
            )

    def mark_file_moved(self, old: str, new: str) -> None:
        with self.tx() as c:
            row = c.execute("SELECT * FROM files WHERE path = ?", (old,)).fetchone()
            if row is None:
                return
            c.execute("DELETE FROM files WHERE path = ?", (new,))
            c.execute("UPDATE files SET path = ?, last_seen = ? WHERE path = ?", (new, now_iso(), old))

    def files_with_sha(self, sha256: str) -> list[str]:
        return [
            r["path"] for r in self._all("SELECT path FROM files WHERE sha256 = ? AND present = 1", (sha256,))
        ]

    # ------------------------------------------------------------------ books
    def get_book(self, sha256: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM books WHERE sha256 = ?", (sha256,))

    def get_metadata(
        self, sha256: str, extractor_version: int
    ) -> tuple[EpubMetadata | None, str | None] | None:
        row = self.get_book(sha256)
        if row is None or row["extractor_version"] != extractor_version:
            return None
        meta = EpubMetadata.from_dict(json.loads(row["metadata_json"])) if row["metadata_json"] else None
        return meta, row["error"]

    def save_metadata(
        self, sha256: str, meta: EpubMetadata | None, error: str | None, extractor_version: int
    ) -> None:
        with self.tx() as c:
            c.execute(
                """INSERT INTO books(sha256, metadata_json, error, title, authors_json, isbn, language,
                                     extractor_version, extracted_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(sha256) DO UPDATE SET metadata_json=excluded.metadata_json,
                   error=excluded.error, title=excluded.title, authors_json=excluded.authors_json,
                   isbn=excluded.isbn, language=excluded.language,
                   extractor_version=excluded.extractor_version, extracted_at=excluded.extracted_at""",
                (
                    sha256,
                    _dumps(meta.to_dict()) if meta else None,
                    error,
                    meta.title if meta else None,
                    _dumps(meta.authors) if meta else "[]",
                    meta.isbn if meta else None,
                    meta.language if meta else None,
                    extractor_version,
                    now_iso(),
                ),
            )

    def get_classification(self, sha256: str, key: str | None = None) -> Classification | None:
        row = self.get_book(sha256)
        if row is None or not row["classification_json"]:
            return None
        if key is not None and row["classifier_key"] != key:
            return None
        return Classification.from_dict(json.loads(row["classification_json"]))

    def save_classification(self, sha256: str, cls: Classification, key: str) -> None:
        with self.tx() as c:
            c.execute(
                "UPDATE books SET classification_json=?, classifier_key=?, classified_at=? WHERE sha256=?",
                (_dumps(cls.to_dict()), key, now_iso(), sha256),
            )

    def get_overrides(self, sha256: str) -> dict[str, Any]:
        row = self.get_book(sha256)
        if row is None or not row["overrides_json"]:
            return {}
        return json.loads(row["overrides_json"])

    def all_overrides(self) -> dict[str, dict[str, Any]]:
        rows = self._all("SELECT sha256, overrides_json FROM books WHERE overrides_json IS NOT NULL")
        return {r["sha256"]: json.loads(r["overrides_json"]) for r in rows if r["overrides_json"]}

    def set_overrides(self, sha256: str, overrides: dict[str, Any] | None) -> None:
        with self.tx() as c:
            c.execute(
                "UPDATE books SET overrides_json=? WHERE sha256=?",
                (_dumps(overrides) if overrides else None, sha256),
            )

    # ------------------------------------------------------------------ LLM cache
    def get_llm_response(self, sha256: str, level: int, model: str, prompt_hash: str) -> dict | None:
        row = self._one(
            "SELECT response_json FROM analysis WHERE sha256=? AND level=? AND model=? AND prompt_hash=?",
            (sha256, level, model, prompt_hash),
        )
        return json.loads(row["response_json"]) if row else None

    def save_llm_response(
        self, sha256: str, level: int, model: str, prompt_hash: str, response: dict, duration: float
    ) -> None:
        with self.tx() as c:
            c.execute(
                """INSERT OR REPLACE INTO analysis(sha256, level, model, prompt_hash, response_json, duration, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (sha256, level, model, prompt_hash, _dumps(response), duration, now_iso()),
            )

    def count_llm_responses(self) -> int:
        row = self._one("SELECT COUNT(*) AS n FROM analysis")
        return int(row["n"]) if row else 0

    # ------------------------------------------------------------------ authors / series
    def register_author(self, canonical: str, key: str, variant: str | None = None) -> None:
        with self.tx() as c:
            row = c.execute("SELECT variants_json FROM authors WHERE key=?", (key,)).fetchone()
            variants = set(json.loads(row["variants_json"])) if row else set()
            if variant:
                variants.add(variant)
            c.execute(
                """INSERT INTO authors(key, canonical, variants_json) VALUES (?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET variants_json=excluded.variants_json""",
                (key, canonical, _dumps(sorted(variants))),
            )

    def register_authors(self, items: list[tuple[str, str, str]]) -> None:
        """Bulk version of register_author: [(canonical, key, variant)], one transaction."""
        if not items:
            return
        with self.tx() as c:
            existing = {
                r["key"]: set(json.loads(r["variants_json"]))
                for r in c.execute("SELECT key, variants_json FROM authors").fetchall()
            }
            canon_of: dict[str, str] = {}
            for canonical, key, variant in items:
                existing.setdefault(key, set()).add(variant)
                canon_of.setdefault(key, canonical)
            for key, canonical in canon_of.items():
                c.execute(
                    """INSERT INTO authors(key, canonical, variants_json) VALUES (?, ?, ?)
                       ON CONFLICT(key) DO UPDATE SET variants_json=excluded.variants_json""",
                    (key, canonical, _dumps(sorted(existing[key]))),
                )

    def author_override(self, key: str) -> str | None:
        row = self._one("SELECT user_override FROM authors WHERE key=?", (key,))
        return row["user_override"] if row and row["user_override"] else None

    def set_author_override(self, key: str, canonical: str | None) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO authors(key, canonical, user_override) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET user_override=excluded.user_override",
                (key, canonical or key, canonical),
            )

    def author_aliases(self) -> dict[str, str]:
        """compact(variant) -> spelling chosen by the user."""
        rows = self._all(
            "SELECT key, user_override FROM authors WHERE user_override IS NOT NULL AND user_override != ''"
        )
        return {r["key"]: r["user_override"] for r in rows}

    def known_surnames(self) -> set[str]:
        from epub_librarian.core.text import compact

        return {compact(r["canonical"].split(",")[0]) for r in self._all("SELECT canonical FROM authors")}

    def register_series(self, key: str, name: str, author_key: str | None) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT OR IGNORE INTO series(key, name, author_key) VALUES (?, ?, ?)",
                (key, name, author_key),
            )

    # ------------------------------------------------------------------ journal
    def create_batch(
        self, kind: str, description: str, source: str = "", destination: str = "", mode: str = ""
    ) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO batches(created_at, kind, status, description, source, destination, mode) "
                "VALUES (?, ?, 'running', ?, ?, ?, ?)",
                (now_iso(), kind, description, source, destination, mode),
            )
            return int(cur.lastrowid)

    def set_batch_status(self, batch_id: int, status: str) -> None:
        with self.tx() as c:
            c.execute("UPDATE batches SET status=? WHERE id=?", (status, batch_id))

    def get_batch(self, batch_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM batches WHERE id=?", (batch_id,))

    def list_batches(self, limit: int = 100) -> list[sqlite3.Row]:
        return self._all(
            """SELECT b.*, (SELECT COUNT(*) FROM operations o WHERE o.batch_id=b.id AND o.status='done') AS done_count,
                      (SELECT COUNT(*) FROM operations o WHERE o.batch_id=b.id) AS op_count
               FROM batches b ORDER BY b.id DESC LIMIT ?""",
            (limit,),
        )

    def last_undoable_batch(self) -> sqlite3.Row | None:
        return self._one(
            "SELECT * FROM batches WHERE kind IN ('organize', 'edit') AND status IN ('applied', 'partial') ORDER BY id DESC LIMIT 1"
        )

    def add_operation(
        self, batch_id: int, op: str, src: str, dst: str, sha256: str | None, size: int | None
    ) -> int:
        ts = now_iso()
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO operations(batch_id, op, src, dst, sha256, size, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
                (batch_id, op, src, dst, sha256, size, ts, ts),
            )
            return int(cur.lastrowid)

    def update_operation(self, op_id: int, status: str, error: str | None = None) -> None:
        with self.tx() as c:
            c.execute(
                "UPDATE operations SET status=?, error=?, updated_at=? WHERE id=?",
                (status, error, now_iso(), op_id),
            )

    def batch_operations(self, batch_id: int) -> list[OperationRecord]:
        rows = self._all("SELECT * FROM operations WHERE batch_id=? ORDER BY id", (batch_id,))
        return [self._op(r) for r in rows]

    def pending_operations(self) -> list[OperationRecord]:
        return [self._op(r) for r in self._all("SELECT * FROM operations WHERE status='pending' ORDER BY id")]

    @staticmethod
    def _op(r: sqlite3.Row) -> OperationRecord:
        return OperationRecord(
            id=r["id"], batch_id=r["batch_id"], op=r["op"], src=r["src"], dst=r["dst"], sha256=r["sha256"],
            size=r["size"], status=r["status"], error=r["error"], created_at=r["created_at"],
        )  # fmt: skip

    def add_created_dir(self, batch_id: int, path: str) -> None:
        with self.tx() as c:
            c.execute("INSERT OR IGNORE INTO created_dirs(batch_id, path) VALUES (?, ?)", (batch_id, path))

    def created_dirs(self, batch_id: int) -> list[str]:
        return [r["path"] for r in self._all("SELECT path FROM created_dirs WHERE batch_id=?", (batch_id,))]

    def save_metadata_backup(self, op_id: int, fmt: str, backup: bytes, backup_name: str,
                             original_size: int, original_sha: str, new_sha: str) -> None:  # fmt: skip
        with self.tx() as c:
            c.execute(
                "INSERT OR REPLACE INTO metadata_backups VALUES (?, ?, ?, ?, ?, ?, ?)",
                (op_id, fmt, backup, backup_name, original_size, original_sha, new_sha),
            )

    def get_metadata_backup(self, op_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM metadata_backups WHERE op_id=?", (op_id,))

    def clone_book(self, old_sha: str, new_sha: str) -> None:
        """A file whose metadata were rewritten keeps its analysis (no new LLM call)."""
        with self.tx() as c:
            row = c.execute(
                "SELECT classification_json, classifier_key, classified_at, overrides_json FROM books WHERE sha256=?",
                (old_sha,),
            ).fetchone()
            if row is None:
                return
            c.execute(
                "UPDATE books SET classification_json=?, classifier_key=?, classified_at=?, overrides_json=? WHERE sha256=?",
                (
                    row["classification_json"],
                    row["classifier_key"],
                    row["classified_at"],
                    row["overrides_json"],
                    new_sha,
                ),
            )

    # ------------------------------------------------------------------ review decisions (checked / unchecked)
    def save_decisions(self, decisions: dict[str, bool]) -> None:
        if not decisions:
            return
        ts = now_iso()
        with self.tx() as c:
            c.executemany(
                "INSERT OR REPLACE INTO decisions(key, selected, updated_at) VALUES (?, ?, ?)",
                [(k, int(v), ts) for k, v in decisions.items()],
            )

    def get_decisions(self) -> dict[str, bool]:
        return {r["key"]: bool(r["selected"]) for r in self._all("SELECT key, selected FROM decisions")}

    # ------------------------------------------------------------------ settings
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self._one("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self.tx() as c:
            c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (key, value))

    # ------------------------------------------------------------------ embeddings (V2)
    def save_embedding(self, sha256: str, model: str, text_hash: str, vector: bytes) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT OR REPLACE INTO embeddings(sha256, model, text_hash, vector) VALUES (?, ?, ?, ?)",
                (sha256, model, text_hash, vector),
            )

    def get_embedding_hash(self, sha256: str, model: str) -> str | None:
        row = self._one("SELECT text_hash FROM embeddings WHERE sha256=? AND model=?", (sha256, model))
        return row["text_hash"] if row else None

    def all_embeddings(self, model: str) -> list[tuple[str, bytes]]:
        return [
            (r["sha256"], r["vector"])
            for r in self._all("SELECT sha256, vector FROM embeddings WHERE model=?", (model,))
        ]
