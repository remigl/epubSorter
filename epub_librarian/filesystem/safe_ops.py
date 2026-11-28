"""Extremely careful file moves.

Guarantees:
* a destination is NEVER overwritten (atomic "no-replace" primitives, not just a check);
* the source file is only removed once an identical, verified copy exists (cross-volume moves);
* any error leaves the source untouched (partial copies are our own temp files and are removed);
* books (EPUB, PDF) are never deleted: the only removal is the source of a *completed and verified* move.
"""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import sys
import uuid
from dataclasses import dataclass, field
from typing import Callable

from epub_librarian.core.errors import CollisionError, FileOperationError

CHUNK = 1024 * 1024
BOOK_EXTENSIONS = (".epub", ".pdf")  # the only files this module ever moves


def norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(p)))


def is_within(path: str, root: str) -> bool:
    p, r = norm(path), norm(root)
    try:
        return os.path.commonpath([p, r]) == r and p != r
    except ValueError:  # different drives on Windows
        return False


def same_device(a: str, b_dir: str) -> bool:
    try:
        return os.stat(a).st_dev == os.stat(b_dir).st_dev
    except OSError:
        return False


def ensure_dirs(directory: str, on_created: Callable[[str], None] | None = None) -> None:
    """mkdir -p, reporting each directory actually created (for undo cleanup)."""
    directory = os.path.abspath(directory)
    missing = []
    d = directory
    while not os.path.isdir(d):
        if os.path.lexists(d):
            raise FileOperationError(f"Un fichier porte déjà le nom du dossier : {d}")
        missing.append(d)
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    for m in reversed(missing):
        try:
            os.mkdir(m)
        except FileExistsError:
            if not os.path.isdir(m):
                raise FileOperationError(f"Impossible de créer le dossier {m}") from None
            continue
        if on_created:
            on_created(m)


def rename_no_replace(src: str, dst: str) -> None:
    """Atomic rename that fails if ``dst`` exists (same filesystem only)."""
    if sys.platform == "win32":
        try:
            os.rename(src, dst)  # MoveFileEx without REPLACE_EXISTING: refuses existing targets
        except FileExistsError as e:
            raise CollisionError(f"La destination existe déjà : {dst}") from e
        return
    try:
        os.link(src, dst)  # fails atomically with EEXIST
    except FileExistsError as e:
        raise CollisionError(f"La destination existe déjà : {dst}") from e
    except OSError as e:
        if e.errno not in (
            errno.EPERM,
            errno.EOPNOTSUPP,
            errno.ENOTSUP,
            errno.EXDEV,
            errno.EACCES,
            errno.EMLINK,
        ):
            raise
        # Filesystem without hard links (FAT, exFAT, some network shares): check + rename.
        if os.path.lexists(dst):
            raise CollisionError(f"La destination existe déjà : {dst}") from None
        os.rename(src, dst)
        return
    try:
        os.unlink(src)
    except OSError:
        # Undo the extra link: dst points to the same data, the source is still intact.
        try:
            os.unlink(dst)
        finally:
            raise


def copy_verified(src: str, dst: str, expected_sha: str | None = None) -> str:
    """Copy to a temp file next to ``dst``, fsync, verify the hash, then publish without replacing."""
    d = os.path.dirname(dst)
    tmp = os.path.join(d, f".{os.path.basename(dst)}.{uuid.uuid4().hex[:8]}.part")
    h_src = hashlib.sha256()
    try:
        with open(src, "rb") as fi, open(tmp, "xb") as fo:
            while True:
                block = fi.read(CHUNK)
                if not block:
                    break
                h_src.update(block)
                fo.write(block)
            fo.flush()
            os.fsync(fo.fileno())
        digest = h_src.hexdigest()
        if expected_sha and digest != expected_sha:
            raise FileOperationError("Le fichier source a changé pendant la copie")
        h_dst = hashlib.sha256()
        with open(tmp, "rb") as fv:
            for block in iter(lambda: fv.read(CHUNK), b""):
                h_dst.update(block)
        if h_dst.hexdigest() != digest:
            raise FileOperationError("La copie ne correspond pas à l'original (erreur disque ?)")
        try:
            shutil.copystat(src, tmp)
        except OSError:
            pass
        rename_no_replace(tmp, dst)
        return digest
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)  # only ever our own temporary copy


@dataclass
class MoveOutcome:
    src: str
    dst: str
    mode: str  # "rename" | "copy+remove" | "copy"
    created_dirs: list[str] = field(default_factory=list)


def safe_move(
    src: str,
    dst: str,
    *,
    root: str | None = None,
    expected_size: int | None = None,
    expected_mtime_ns: int | None = None,
    expected_sha: str | None = None,
    copy_only: bool = False,
    on_dir_created: Callable[[str], None] | None = None,
) -> MoveOutcome:
    src = os.path.abspath(src)
    dst = os.path.abspath(dst)
    # 1. source exists
    if not os.path.isfile(src) or os.path.islink(src):
        raise FileOperationError(f"Fichier source introuvable : {src}")
    # 2. destination valid
    if root is not None and not is_within(dst, root):
        raise FileOperationError(f"Destination hors de la bibliothèque refusée : {dst}")
    src_ext = os.path.splitext(src)[1].lower()
    if src_ext not in BOOK_EXTENSIONS or os.path.splitext(dst)[1].lower() != src_ext:
        raise FileOperationError(f"Destination invalide (extension) : {dst}")
    if norm(src) == norm(dst):
        raise FileOperationError("Source et destination identiques")
    st = os.stat(src)
    if expected_size is not None and st.st_size != expected_size:
        raise FileOperationError("Le fichier a été modifié depuis l'analyse : relancez l'analyse")
    if expected_mtime_ns is not None and st.st_mtime_ns != expected_mtime_ns:
        raise FileOperationError("Le fichier a été modifié depuis l'analyse : relancez l'analyse")
    # 3. collision (checked again atomically by rename_no_replace)
    if os.path.lexists(dst):
        raise CollisionError(f"La destination existe déjà : {dst}")
    # 4. folders
    created: list[str] = []

    def _created(path: str) -> None:
        created.append(path)
        if on_dir_created:
            on_dir_created(path)

    ensure_dirs(os.path.dirname(dst), _created)
    # 5. move
    if copy_only:
        copy_verified(src, dst, expected_sha)
        mode = "copy"
    elif same_device(src, os.path.dirname(dst)):
        rename_no_replace(src, dst)
        mode = "rename"
    else:
        copy_verified(src, dst, expected_sha)
        # Remove the source only now that a verified copy exists.
        os.unlink(src)
        mode = "copy+remove"
    # 7. verify
    if not os.path.isfile(dst) or os.path.getsize(dst) != st.st_size:
        raise FileOperationError(f"Vérification échouée après déplacement : {dst}")
    return MoveOutcome(src=src, dst=dst, mode=mode, created_dirs=created)


def remove_empty_dirs(dirs: list[str]) -> int:
    """Remove the given directories if (and only if) they are empty. Deepest first."""
    removed = 0
    for d in sorted(set(dirs), key=lambda p: -len(p)):
        try:
            os.rmdir(d)  # fails when not empty: nothing is ever deleted recursively
            removed += 1
        except OSError:
            pass
    return removed
