"""Series detection: "Dune 01", "Dune - Tome 1", "Dune, Book One", "Dune #1", "(Dune, tome 01)"..."""

from __future__ import annotations

import re
from dataclasses import dataclass

from epub_librarian.core.text import collapse_ws, fold

_WORDS = {
    # English
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "first": 1, "second": 2, "third": 3,
    "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
    # French
    "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "sept": 7, "huit": 8,
    "neuf": 9, "dix": 10, "onze": 11, "douze": 12, "premier": 1, "premiere": 1, "deuxieme": 2,
    "troisieme": 3, "quatrieme": 4, "cinquieme": 5, "sixieme": 6, "septieme": 7, "huitieme": 8,
    "neuvieme": 9, "dixieme": 10,
}  # fmt: skip
_ROMAN = {
    "i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10,
    "xi": 11, "xii": 12, "xiii": 13, "xiv": 14, "xv": 15, "xvi": 16, "xvii": 17, "xviii": 18,
    "xix": 19, "xx": 20,
}  # fmt: skip
_KEYWORDS = (
    r"tome|tomes|t\.?|book|livre|vol\.?|volume|volumes|part|partie|band|libro|episode|épisode|"
    r"cycle|saison|season|no\.?|n°|nº|num[ée]ro|number"
)
_NUM = r"(?P<num>\d{1,3}(?:[.,]\d)?|[ivxlIVXL]{1,5}|[A-Za-zéèÉ]+)"


@dataclass
class SeriesInfo:
    name: str | None
    number: float | None
    confidence: float
    title: str | None  # remaining title once the series marker is removed
    marker: str  # which rule matched (debug / tests)


def parse_number(tok: str | None, allow_roman: bool = True, allow_words: bool = True) -> float | None:
    if tok is None:
        return None
    t = tok.strip().rstrip(".")
    if re.fullmatch(r"\d{1,3}(?:[.,]\d)?", t):
        return float(t.replace(",", "."))
    f = fold(t)
    if allow_words and f in _WORDS:
        return float(_WORDS[f])
    if allow_roman and f in _ROMAN:
        return float(_ROMAN[f])
    return None


def format_series_number(n: float | None, padding: int = 2) -> str:
    if n is None:
        return ""
    if float(n).is_integer():
        return f"{int(n):0{padding}d}"
    whole, frac = str(float(n)).split(".")
    return f"{int(whole):0{padding}d}.{frac}"


def _clean(s: str | None) -> str | None:
    if s is None:
        return None
    s = collapse_ws(s).strip(" -–—:,;.#([{")
    s = s.rstrip(")]}").strip()
    return s or None


_RULES: list[tuple[str, re.Pattern[str], float]] = [
    # "Title (Series #1)" / "Title (Series, Book 1)" / "Title [Series 01]"
    (
        "paren",
        re.compile(
            rf"^(?P<title>.+?)\s*[\(\[]\s*(?P<series>[^()\[\]]+?)\s*(?:,|\s)\s*(?:(?:{_KEYWORDS})\s*)?#?\s*{_NUM}\s*[\)\]]\s*$",
            re.I,
        ),
        0.85,
    ),
    # "[Series 01] Title"
    (
        "leading-bracket",
        re.compile(rf"^\s*[\(\[]\s*(?P<series>[^()\[\]]+?)\s*#?\s*{_NUM}\s*[\)\]]\s*(?P<title>.+)$", re.I),
        0.8,
    ),
    # "Series - Tome 1 - Title" / "Series, tome 1 : Title" / "Series T01 Title"
    (
        "keyword",
        re.compile(
            rf"^(?P<series>.+?)\s*[,\-–—:]?\s*\b(?:{_KEYWORDS})\s*#?\s*{_NUM}\b\s*(?:[\-–—:.,]\s*(?P<title>.+))?$",
            re.I,
        ),
        0.85,
    ),
    # "Series #1 - Title" / "Series #1"
    (
        "hash",
        re.compile(
            r"^(?P<series>.+?)\s*#\s*(?P<num>\d{1,3}(?:[.,]\d)?)\s*(?:[\-–—:]\s*(?P<title>.+))?$", re.I
        ),
        0.85,
    ),
    # "Series 01 - Title" / "Series - 01 - Title"
    (
        "number-dash",
        re.compile(r"^(?P<series>.+?)\s*[\-–—,]?\s+(?P<num>\d{1,3}(?:[.,]\d)?)\s*[\-–—:]\s*(?P<title>.+)$"),
        0.7,
    ),
    # "Dune 01" / "Dune 1" (weak: "Catch 22", "1984"...)
    ("trailing-number", re.compile(r"^(?P<series>.*?[A-Za-zÀ-ÿ].*?)\s*[\-–—,]?\s+(?P<num>\d{1,2})$"), 0.55),
    # "01 - Title": number known, series unknown
    ("leading-number", re.compile(r"^(?P<num>\d{1,3})\s*[\-–—.]\s+(?P<title>.+)$"), 0.45),
]

# Titles where a trailing number belongs to the title, not to a series.
_NUMBER_IS_TITLE = re.compile(
    r"^(?:catch|apollo|area|room|ocean|blink|chapter|sector|district|agent)\b", re.I
)


def parse_series(text: str | None) -> SeriesInfo | None:
    if not text or len(text) < 2:
        return None
    s = collapse_ws(text)
    for marker, rx, conf in _RULES:
        m = rx.match(s)
        if not m:
            continue
        gd = m.groupdict()
        allow_words = marker in ("keyword", "paren")
        num = parse_number(gd.get("num"), allow_roman=marker in ("keyword", "paren"), allow_words=allow_words)
        if num is None or num > 999:
            continue
        series = _clean(gd.get("series"))
        title = _clean(gd.get("title"))
        if marker == "trailing-number" and (not series or _NUMBER_IS_TITLE.match(series)):
            continue
        if series and re.fullmatch(rf"(?:{_KEYWORDS})\.?", series, re.I):
            continue
        if series and re.fullmatch(r"[\d\s]+", series):
            continue
        return SeriesInfo(name=series, number=num, confidence=conf, title=title, marker=marker)
    return None
