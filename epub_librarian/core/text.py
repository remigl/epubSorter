"""Small text helpers used for comparisons (never for display)."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

_WS = re.compile(r"\s+")
_NON_ALNUM = re.compile(r"[^0-9a-z]+")


def strip_accents(s: str) -> str:
    nfkd = unicodedata.normalize("NFKD", s)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def collapse_ws(s: str) -> str:
    return _WS.sub(" ", s).strip()


def fold(s: str | None) -> str:
    """Lowercase, accent-free, punctuation-free key: "L'Été, 1984!" -> "l ete 1984"."""
    if not s:
        return ""
    s = strip_accents(s).lower().replace("œ", "oe").replace("æ", "ae").replace("ß", "ss")
    return collapse_ws(_NON_ALNUM.sub(" ", s))


def compact(s: str | None) -> str:
    """Like fold() but without spaces: used to match "J.R.R." and "J. R. R."."""
    return fold(s).replace(" ", "")


def similarity(a: str | None, b: str | None) -> float:
    fa, fb = fold(a), fold(b)
    if not fa or not fb:
        return 0.0
    if fa == fb:
        return 1.0
    return SequenceMatcher(None, fa, fb).ratio()


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)
