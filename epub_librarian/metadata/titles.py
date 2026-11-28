"""Title cleaning, junk detection and comparison keys."""

from __future__ import annotations

import os
import re

from epub_librarian.core.text import collapse_ws, fold, nfc

_TAGS = re.compile(
    r"\s*[\[\(\{](?:epub\d?|e-?book|retail|ebook|fr|french|vf|v\.?f\.?|z-lib(?:\.org)?|calibre|"
    r"french edition|édition française|edition francaise|english edition|kindle edition|"
    r"version française|v\d+(?:\.\d+)?|converted|scan|ocr|illustr[ée]e?s?|corrig[ée]e?|1|2|3)[\]\)\}]\s*",
    re.I,
)
_TRAILING_COPY = re.compile(r"(?:\s*[-_ ]\s*(?:copie|copy|final|finale|v\d+|new|nouveau))+$|\s*\(\d\)$", re.I)
_JUNK_PATTERNS = [
    re.compile(p, re.I)
    for p in (
        r"^(?:img|dsc|scan|doc|document|file|fichier|book|livre|ebook|epub|untitled|sans[ _-]?titre|"
        r"unknown|inconnu|titre|title|new|nouveau|output|export|temp|tmp|test)[\s_\-]*\d*$",
        r"^[\d\s_\-\.]+$",  # only digits: ISBN, timestamps...
        r"^(?:livre|book)[\s_\-]*(?:final|finale|v\d+)?$",
        r"^microsoft word\s*-",
        r"\.(?:docx?|rtf|odt|pdf|txt|html?)$",
        r"^[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}",  # uuid
        r"^[a-z0-9]{24,}$",  # hashes
    )
]
_LEADING_ARTICLES = re.compile(r"^(?:the|a|an|le|la|les|l|un|une|der|die|das|el|los|las|il|lo)\s+", re.I)


def clean_title(raw: str | None) -> str | None:
    if not raw:
        return None
    s = nfc(str(raw)).strip()
    s = re.sub(r"\.(?:epub|pdf)$", "", s, flags=re.I)
    if "_" in s and " " not in s:
        s = s.replace("_", " ")
    prev = None
    while prev != s:
        prev = s
        s = _TAGS.sub(" ", s)
        s = _TRAILING_COPY.sub("", s)
    s = collapse_ws(s).strip(" -–—_.,;")
    return s or None


def is_junk_title(title: str | None, filename: str | None = None) -> bool:
    if not title or not title.strip():
        return True
    t = title.strip()
    if any(p.search(t) for p in _JUNK_PATTERNS):
        return True
    if filename:
        stem = os.path.splitext(os.path.basename(filename))[0]
        # a title that just repeats an obviously junk file name
        if fold(stem) == fold(t) and any(p.search(stem) for p in _JUNK_PATTERNS):
            return True
    return len(fold(t)) < 1


def title_key(title: str | None) -> str:
    """Key used for duplicate detection: case/accent/article/punctuation insensitive."""
    if not title:
        return ""
    s = fold(clean_title(title) or "")
    s = _LEADING_ARTICLES.sub("", s)
    return s.strip()


def split_subtitle(title: str) -> tuple[str, str | None]:
    """ "Sapiens: A Brief History" -> ("Sapiens", "A Brief History")."""
    m = re.match(r"^(.{3,}?)\s*[:：]\s+(.{3,})$", title)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return title, None


def strip_author_from_title(title: str, authors: list[str]) -> str:
    """ "Foundation - Isaac Asimov" -> "Foundation" when Isaac Asimov is a known author."""
    from epub_librarian.metadata.authors import display_name, surname_key

    for a in authors:
        for variant in {a, display_name(a)}:
            for pat in (rf"\s*[-–—:]\s*{re.escape(variant)}\s*$", rf"^\s*{re.escape(variant)}\s*[-–—:]\s*"):
                new = re.sub(pat, "", title, flags=re.I)
                if new != title and new.strip():
                    return new.strip()
        sk = surname_key(a)
        parts = re.split(r"\s+[-–—]\s+", title)
        if len(parts) == 2:
            for i in (0, 1):
                if fold(parts[i]).replace(" ", "") == sk:
                    return parts[1 - i].strip()
    return title
