"""Filesystem safety: never overwrite, never lose a file, roll back on errors."""

import errno
import os

import pytest

from epub_librarian.core.errors import CollisionError, FileOperationError
from epub_librarian.filesystem import safe_ops
from epub_librarian.filesystem.hashing import sha256_file
from epub_librarian.filesystem.safe_ops import (
    copy_verified,
    ensure_dirs,
    is_within,
    remove_empty_dirs,
    rename_no_replace,
    safe_move,
)


@pytest.fixture
def src(tmp_path):
    p = tmp_path / "src" / "livre.epub"
    p.parent.mkdir()
    p.write_bytes(b"EPUB CONTENT " * 1000)
    return p


def test_simple_move_creates_dirs(tmp_path, src):
    dst = tmp_path / "lib" / "Fiction" / "A" / "livre.epub"
    created = []
    out = safe_move(str(src), str(dst), root=str(tmp_path / "lib"), on_dir_created=created.append)
    assert out.mode == "rename" and dst.exists() and not src.exists()
    assert str(tmp_path / "lib") in created and len(created) == 3


def test_never_overwrites(tmp_path, src):
    dst = tmp_path / "lib" / "livre.epub"
    dst.parent.mkdir()
    dst.write_bytes(b"OTHER BOOK")
    with pytest.raises(CollisionError):
        safe_move(str(src), str(dst))
    assert dst.read_bytes() == b"OTHER BOOK" and src.exists()


def test_rename_no_replace_is_atomic_against_races(tmp_path, src):
    dst = tmp_path / "x.epub"
    dst.write_bytes(b"racer")
    with pytest.raises(CollisionError):
        rename_no_replace(str(src), str(dst))
    assert dst.read_bytes() == b"racer" and src.exists()


def test_missing_source(tmp_path):
    with pytest.raises(FileOperationError):
        safe_move(str(tmp_path / "nope.epub"), str(tmp_path / "lib" / "x.epub"))


def test_destination_outside_library_refused(tmp_path, src):
    with pytest.raises(FileOperationError):
        safe_move(str(src), str(tmp_path / "elsewhere" / "x.epub"), root=str(tmp_path / "lib"))
    with pytest.raises(FileOperationError):
        safe_move(str(src), str(tmp_path / "lib" / ".." / "evil.epub"), root=str(tmp_path / "lib"))
    assert src.exists()


def test_bad_extension_refused(tmp_path, src):
    with pytest.raises(FileOperationError):
        safe_move(str(src), str(tmp_path / "lib" / "x.txt"))


def test_modified_since_analysis(tmp_path, src):
    st = src.stat()
    with pytest.raises(FileOperationError):
        safe_move(str(src), str(tmp_path / "lib" / "x.epub"), expected_size=st.st_size + 1)
    assert src.exists()


def test_cross_device_move_verifies_then_removes_source(tmp_path, src, monkeypatch):
    sha = sha256_file(src)
    monkeypatch.setattr(safe_ops, "same_device", lambda a, b: False)
    dst = tmp_path / "other" / "livre.epub"
    out = safe_move(str(src), str(dst), expected_sha=sha)
    assert out.mode == "copy+remove" and sha256_file(dst) == sha and not src.exists()
    assert not [f for f in os.listdir(dst.parent) if f.endswith(".part")]


def test_interrupted_copy_keeps_source(tmp_path, src, monkeypatch):
    monkeypatch.setattr(safe_ops, "same_device", lambda a, b: False)
    real_fsync = os.fsync

    def boom(fd):
        real_fsync(fd)
        raise OSError(errno.EIO, "disque débranché")

    monkeypatch.setattr(safe_ops.os, "fsync", boom)
    dst = tmp_path / "other" / "livre.epub"
    with pytest.raises(OSError):
        safe_move(str(src), str(dst))
    assert src.exists() and not dst.exists()
    assert not [f for f in os.listdir(dst.parent) if f.endswith(".part")]  # temp copy cleaned


def test_corrupted_copy_detected(tmp_path, src):
    with pytest.raises(FileOperationError):
        copy_verified(str(src), str(tmp_path / "x.epub"), expected_sha="0" * 64)
    assert not (tmp_path / "x.epub").exists() and src.exists()


def test_interrupted_rename_keeps_source(tmp_path, src, monkeypatch):
    def fail(*a, **k):
        raise OSError(errno.EIO, "panne")

    monkeypatch.setattr(safe_ops.os, "link", fail)
    monkeypatch.setattr(safe_ops.os, "rename", fail)
    with pytest.raises(OSError):
        safe_move(str(src), str(tmp_path / "lib" / "x.epub"))
    assert src.exists() and not (tmp_path / "lib" / "x.epub").exists()


def test_unlink_failure_after_link_rolls_back(tmp_path, src, monkeypatch):
    if os.name == "nt":
        pytest.skip("POSIX hard-link path")
    real_unlink = os.unlink
    calls = {"n": 0}

    def flaky(path, *a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError("verrouillé")
        return real_unlink(path, *a, **k)

    monkeypatch.setattr(safe_ops.os, "unlink", flaky)
    dst = tmp_path / "x.epub"
    with pytest.raises(PermissionError):
        rename_no_replace(str(src), str(dst))
    assert src.exists() and not dst.exists()


def test_copy_mode(tmp_path, src):
    out = safe_move(str(src), str(tmp_path / "lib" / "x.epub"), copy_only=True)
    assert out.mode == "copy" and src.exists() and (tmp_path / "lib" / "x.epub").exists()


def test_ensure_dirs_conflict_with_file(tmp_path):
    (tmp_path / "f").write_text("x")
    with pytest.raises(FileOperationError):
        ensure_dirs(str(tmp_path / "f" / "sub"))


def test_remove_empty_dirs_only(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "keep.epub").write_text("x")
    remove_empty_dirs([str(tmp_path / "a"), str(tmp_path / "a" / "b"), str(tmp_path / "c")])
    assert not (tmp_path / "a").exists() and (tmp_path / "c" / "keep.epub").exists()


def test_is_within(tmp_path):
    assert is_within(str(tmp_path / "lib" / "x"), str(tmp_path / "lib"))
    assert not is_within(str(tmp_path / "library2" / "x"), str(tmp_path / "lib"))
    assert not is_within(str(tmp_path / "lib"), str(tmp_path / "lib"))
