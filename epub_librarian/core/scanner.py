"""Directory scan: find books (EPUB, PDF), hash them (incrementally) and extract metadata in parallel."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from epub_librarian.core.errors import EpubError
from epub_librarian.core.events import CancelToken, ProgressCallback, safe_progress
from epub_librarian.core.logging_setup import get_logger
from epub_librarian.core.models import BookFile, EpubMetadata
from epub_librarian.database.db import Database
from epub_librarian.filesystem.hashing import sha256_file
from epub_librarian.formats import SUPPORTED_EXTENSIONS, read_metadata
from epub_librarian.metadata.authors import author_key, canonical_author

log = get_logger("scan")

EXTRACTOR_VERSION = 2  # 2: format / page_count / has_text fields, PDF support
INTERNAL_DIR = ".epub-librarian"


@dataclass
class ScanResult:
    books: list[BookFile] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    hashed: int = 0
    reused: int = 0

    @property
    def valid(self) -> list[BookFile]:
        return [b for b in self.books if b.is_valid]


def find_books(
    root: str, exclude: list[str] | None = None, extensions: tuple[str, ...] = SUPPORTED_EXTENSIONS
) -> list[str]:
    root = os.path.abspath(root)
    excluded = [os.path.normcase(os.path.abspath(e)) for e in (exclude or []) if e]
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames
            if not d.startswith(".") and d != INTERNAL_DIR
            and os.path.normcase(os.path.join(dirpath, d)) not in excluded
        )  # fmt: skip
        for f in sorted(filenames):
            if f.lower().endswith(extensions) and not f.startswith((".", "~$")):
                full = os.path.join(dirpath, f)
                if os.path.isfile(full) and not os.path.islink(full):
                    found.append(full)
    return found


def _workers(n: int) -> int:
    return n if n > 0 else min(8, (os.cpu_count() or 2) + 2)


def _process(path: str, db: Database) -> BookFile:
    st = os.stat(path)
    row = db.get_file(path)
    if row is not None and row["size"] == st.st_size and row["mtime_ns"] == st.st_mtime_ns:
        sha = row["sha256"]
        reused = True
    else:
        sha = sha256_file(path)
        reused = False
    book = BookFile(path=path, sha256=sha, size=st.st_size, mtime_ns=st.st_mtime_ns)
    cached = db.get_metadata(sha, EXTRACTOR_VERSION)
    if cached is not None:
        book.metadata, book.error = cached
    else:
        try:
            book.metadata = read_metadata(path)
        except EpubError as e:
            book.error = str(e)
        except Exception as e:  # never let one hostile file stop a 10 000 books scan
            book.error = f"Erreur inattendue : {type(e).__name__}: {e}"
        db.save_metadata(sha, book.metadata, book.error, EXTRACTOR_VERSION)
    if not reused:
        db.upsert_file(path, sha, st.st_size, st.st_mtime_ns)
    book._reused = reused  # type: ignore[attr-defined]
    return book


def scan_directory(
    root: str,
    db: Database,
    workers: int = 0,
    progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
    exclude: list[str] | None = None,
    extensions: tuple[str, ...] = SUPPORTED_EXTENSIONS,
) -> ScanResult:
    progress = safe_progress(progress)
    paths = find_books(root, exclude, extensions)
    kinds = ", ".join(e.lstrip(".").upper() for e in extensions)
    log.info("Scanning %s files (%s) in %s", f"{len(paths):,}", kinds, root)
    result = ScanResult()
    total = len(paths)
    progress(0, total, "Lecture des fichiers…")
    done = 0
    with ThreadPoolExecutor(max_workers=_workers(workers)) as pool:
        futures = {pool.submit(_process, p, db): p for p in paths}
        try:
            for fut in as_completed(futures):
                if cancel:
                    cancel.raise_if_cancelled()
                p = futures[fut]
                try:
                    book = fut.result()
                except OSError as e:
                    result.errors.append((p, str(e)))
                    log.error("Failed to read file: %s (%s)", p, e)
                else:
                    result.books.append(book)
                    if getattr(book, "_reused", False):
                        result.reused += 1
                    else:
                        result.hashed += 1
                    if book.error:
                        result.errors.append((p, book.error))
                        log.error("Failed to read book: %s (%s)", os.path.basename(p), book.error)
                    else:
                        log.debug("Extracted metadata: %s", os.path.basename(p))
                done += 1
                progress(done, total, os.path.basename(p))
        except BaseException:
            for f in futures:
                f.cancel()
            raise
    result.books.sort(key=lambda b: b.path.lower())
    _register_authors(db, result.books)
    log.info(
        "Scan completed: %d books (%d hashed, %d from cache, %d errors)",
        len(result.books), result.hashed, result.reused, len(result.errors),
    )  # fmt: skip
    return result


def _register_authors(db: Database, books: list[BookFile]) -> None:
    items: list[tuple[str, str, str]] = []
    for b in books:
        meta: EpubMetadata | None = b.metadata
        if not meta:
            continue
        for raw in meta.authors:
            canon = canonical_author(raw)
            if canon:
                items.append((canon, author_key(canon), raw))
    db.register_authors(items)


find_epubs = find_books  # backward compatible name
