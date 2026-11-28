"""ISBN parsing and validation (deterministic: no LLM needed)."""

from __future__ import annotations

import re

_CANDIDATE = re.compile(r"(?<![0-9])(97[89][0-9]{10}|[0-9]{9}[0-9Xx])(?![0-9])")


def _isbn10_ok(s: str) -> bool:
    if len(s) != 10 or not s[:9].isdigit() or not (s[9].isdigit() or s[9] in "Xx"):
        return False
    total = sum((10 - i) * int(c) for i, c in enumerate(s[:9]))
    total += 10 if s[9] in "Xx" else int(s[9])
    return total % 11 == 0


def _isbn13_ok(s: str) -> bool:
    if len(s) != 13 or not s.isdigit():
        return False
    total = sum((1 if i % 2 == 0 else 3) * int(c) for i, c in enumerate(s[:12]))
    return (10 - total % 10) % 10 == int(s[12])


def isbn10_to_13(s: str) -> str:
    core = "978" + s[:9]
    total = sum((1 if i % 2 == 0 else 3) * int(c) for i, c in enumerate(core))
    return core + str((10 - total % 10) % 10)


def normalize_isbn(raw: str | None) -> str | None:
    """Return a valid ISBN-13 or None."""
    if not raw:
        return None
    s = re.sub(r"[\s\-‐‑–.]", "", raw)
    s = re.sub(r"^(?:urn:)?isbn:?", "", s, flags=re.I)
    if _isbn13_ok(s) and s.startswith(("978", "979")):
        return s
    if _isbn10_ok(s):
        return isbn10_to_13(s.upper())
    return None


def find_isbn(text: str | None, strict: bool = False) -> str | None:
    """Find the first valid ISBN in a string.

    ``strict``: the text is not explicitly labelled as an ISBN (e.g. a generic identifier), so
    only 978/979 ISBN-13 or an explicit "isbn" mention are accepted, to avoid false positives
    on UUIDs or random numbers.
    """
    if not text:
        return None
    labelled = "isbn" in text.lower()
    cleaned = re.sub(r"(?<=[0-9])[\s\-‐‑–](?=[0-9Xx])", "", text)
    for m in _CANDIDATE.finditer(cleaned):
        cand = m.group(1)
        if strict and not labelled and len(cand) != 13:
            continue
        iso = normalize_isbn(cand)
        if iso:
            return iso
    return None
