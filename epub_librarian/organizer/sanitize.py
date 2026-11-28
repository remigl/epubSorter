"""File / folder names valid on Windows, macOS and Linux."""

from __future__ import annotations

import re

from epub_librarian.core.text import collapse_ws, nfc

RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_REPLACE = [
    (re.compile(r"\s*:\s*"), " - "),
    (re.compile(r'"'), "'"),
    (re.compile(r"\s*[/\\|]\s*"), "-"),
    (re.compile(r"[<>?*]"), ""),
    (re.compile(r"[\x00-\x1f\x7f]"), ""),
]
MAX_COMPONENT_BYTES = 255  # ext4 / most filesystems


def sanitize_component(name: str | None, max_len: int = 150, fallback: str = "_") -> str:
    s = nfc(name or "")
    for rx, rep in _REPLACE:
        s = rx.sub(rep, s)
    s = re.sub(r"(?:\s*-\s*){2,}", " - ", s)
    s = collapse_ws(s).strip()
    s = s.lstrip(". ").rstrip(". ")  # Windows forbids trailing dots/spaces; leading dot = hidden
    s = truncate(s, max_len)
    if not s:
        s = fallback
    if s.split(".")[0].upper() in RESERVED:
        s = "_" + s
    return s


def truncate(s: str, max_len: int) -> str:
    if len(s) > max_len:
        cut = s[:max_len]
        sp = cut.rfind(" ")
        s = cut[:sp] if sp > max_len * 0.6 else cut
    while len(s.encode("utf-8")) > MAX_COMPONENT_BYTES - 10:
        s = s[:-1]
    return s.rstrip(" .-–,;")


def sanitize_filename(stem: str, ext: str = ".epub", max_len: int = 150) -> str:
    ext = ext if ext.startswith(".") else "." + ext
    return sanitize_component(stem, max_len - len(ext)) + ext.lower()
