"""Classic parsing of file names: "Tolkien - LOTR.epub", "Foundation - Isaac Asimov.epub"..."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from epub_librarian.core.text import collapse_ws, fold
from epub_librarian.metadata.authors import canonical_author, is_junk_author, surname_key
from epub_librarian.metadata.isbn import find_isbn
from epub_librarian.metadata.series import parse_series
from epub_librarian.metadata.titles import clean_title, is_junk_title

_TITLE_WORDS = {
    "the", "of", "and", "a", "an", "in", "on", "to", "for", "with", "le", "la", "les", "des", "du",
    "un", "une", "et", "dans", "sur", "pour", "avec", "au", "aux", "en", "der", "die", "das", "und",
    "el", "los", "las", "il", "lo",
}  # fmt: skip
_SEP = re.compile(r"\s+[-–—]\s+|\s*_-_\s*|\s+--\s+")


@dataclass
class FilenameGuess:
    title: str | None = None
    authors: list[str] = field(default_factory=list)
    series: str | None = None
    series_number: float | None = None
    isbn: str | None = None
    title_confidence: float = 0.0
    author_confidence: float = 0.0
    series_confidence: float = 0.0
    junk: bool = False


def person_score(s: str, known_surnames: set[str] | None = None) -> float:
    """How much does this chunk look like a person's name (0..1)?"""
    s = s.strip()
    if not s or is_junk_author(s) or re.search(r"\d", s):
        return 0.0
    if known_surnames:
        sk = surname_key(s)
        if sk and sk in known_surnames:
            return 0.95
    tokens = s.replace(",", " ").split()
    score = 0.0
    if re.fullmatch(r"[^,]+,\s*[^,]+", s):
        score += 0.45
    if any(re.fullmatch(r"(?:[A-Z]\.){1,4}|[A-Z]{2,3}", t) for t in tokens):
        score += 0.3
    if 2 <= len(tokens) <= 4:
        score += 0.25
        if all(
            t[:1].isupper() or t.lower() in {"de", "du", "van", "von", "der", "le", "la", "d'"}
            for t in tokens
        ):
            score += 0.2
    elif len(tokens) == 1:
        score += 0.1
    elif len(tokens) > 5:
        score -= 0.4
    if any(t.lower() in _TITLE_WORDS - {"de", "du", "le", "la"} for t in tokens):
        score -= 0.35
    return max(0.0, min(score, 0.9))


def parse_filename(path: str, known_surnames: set[str] | None = None) -> FilenameGuess:
    stem = os.path.splitext(os.path.basename(path))[0]
    g = FilenameGuess()
    g.isbn = find_isbn(stem)
    cleaned = clean_title(stem) or ""
    if not cleaned or is_junk_title(cleaned, path):
        g.junk = True
        return g

    parts = [collapse_ws(p) for p in _SEP.split(cleaned) if collapse_ws(p)]
    title_part = cleaned
    author_part: str | None = None
    if len(parts) >= 2:
        left, right = parts[0], parts[-1]
        ls, rs = person_score(left, known_surnames), person_score(right, known_surnames)
        if max(ls, rs) >= 0.3:
            if ls >= rs:  # "Author - Title" (most common convention when tied)
                author_part, title_part = left, " - ".join(parts[1:])
                g.author_confidence = 0.35 + 0.4 * ls
            else:  # "Title - Author" (calibre default)
                author_part, title_part = right, " - ".join(parts[:-1])
                g.author_confidence = 0.35 + 0.4 * rs
        elif len(parts) == 2:  # "Tolkien - LOTR": nothing decisive, assume "Author - Title"
            author_part, title_part = left, right
            g.author_confidence = 0.25
    else:
        m = re.match(r"^(?P<title>.+?)\s*\((?P<author>[^()]+)\)\s*$", cleaned)  # "Title (Author)"
        if m and person_score(m.group("author"), known_surnames) >= 0.4:
            title_part, author_part = m.group("title"), m.group("author")
            g.author_confidence = 0.55

    if author_part:
        canon = canonical_author(author_part)
        if canon:
            g.authors = [canon]
        else:
            g.author_confidence = 0.0

    info = parse_series(title_part)
    if info:
        g.series, g.series_number = info.name, info.number
        g.series_confidence = info.confidence * 0.8
        if info.title:
            title_part = info.title
        elif info.name:
            title_part = info.name
    g.title = clean_title(title_part)
    if g.title and not is_junk_title(g.title):
        g.title_confidence = 0.5 if author_part else 0.4
        if g.title.isupper() and len(g.title) <= 6:  # "LOTR": an abbreviation, not a real title
            g.title_confidence = 0.2
    else:
        g.title = None
    return g


def looks_same_name(a: str, b: str) -> bool:
    return fold(a) == fold(b)
