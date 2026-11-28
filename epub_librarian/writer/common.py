from __future__ import annotations

import os
import uuid

from epub_librarian.core.errors import FileOperationError
from epub_librarian.filesystem.hashing import sha256_file


def temp_path_for(path: str) -> str:
    d, name = os.path.split(os.path.abspath(path))
    return os.path.join(d, f".{name}.{uuid.uuid4().hex[:8]}.part")


def swap_in(tmp: str, path: str) -> None:
    """Atomically replace ``path`` by the verified temporary file ``tmp`` (same folder)."""
    with open(tmp, "rb+") as fh:
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def check_unchanged(path: str, expected_sha: str | None) -> None:
    if expected_sha and sha256_file(path) != expected_sha:
        raise FileOperationError(f"Le fichier a été modifié depuis : métadonnées non restaurées ({path})")


def cleanup(tmp: str) -> None:
    if os.path.exists(tmp):
        os.unlink(tmp)  # only ever our own temporary file
