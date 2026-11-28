"""Canonical author names: "J. R. R. Tolkien", "JRR Tolkien", "Tolkien, J. R. R." -> "Tolkien, J.R.R."."""

from __future__ import annotations

import re

from epub_librarian.core.text import collapse_ws, compact, fold, nfc

# Lower-case particles that, in library convention, follow the given name
# ("Balzac, Honoré de", "La Fontaine, Jean de").
_TRAILING_PARTICLES = {"de", "d'", "d’"}
# Particles that belong to the surname.
_SURNAME_PARTICLES = {
    "de", "d'", "d’", "du", "des", "van", "von", "der", "den", "het", "ten", "ter", "di", "da",
    "del", "della", "dos", "das", "do", "le", "la", "les", "st", "st.", "saint", "al", "el",
    "bin", "ibn", "mac", "zu", "vom",
}  # fmt: skip
_SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv", "fils", "père"}
_JUNK = {
    "unknown", "inconnu", "auteur inconnu", "unknown author", "calibre", "administrator", "admin",
    "user", "owner", "microsoft", "microsoft office user", "n/a", "na", "none", "null", "author",
    "auteur", "-", "?", "epub", "www",
}  # fmt: skip
_SPLIT = re.compile(r"\s*(?:;|&|\band\b|\bet\b|\bund\b|\s/\s|\|)\s*", re.I)
_INITIALS_RUN = re.compile(r"^(?:[A-Z]\.?){1,4}$")


def is_junk_author(name: str | None) -> bool:
    if not name or not name.strip():
        return True
    f = fold(name)
    return f in _JUNK or bool(re.fullmatch(r"[\d\W_]+", name)) or "http" in f


def split_authors(raw: str) -> list[str]:
    """ "Terry Pratchett & Neil Gaiman" -> two authors. Never splits on commas ("Tolkien, J.R.R.")."""
    parts = [collapse_ws(p) for p in _SPLIT.split(raw or "")]
    return [p for p in parts if p]


_VOWELS = set("AEIOUY")


def _is_initials(tok: str, all_caps_name: bool = False) -> bool:
    """ "J.", "J.R.R.", "JRR", "JK", "C.S." are initials; "IAN" in "IAN BANKS" is not."""
    t = tok.replace(".", "")
    if not t or not t.isalpha() or not t.isupper() or len(t) > 4 or not _INITIALS_RUN.match(tok):
        return False
    if "." in tok or len(t) <= 2:
        return True
    has_vowel = any(c in _VOWELS for c in t)
    return not has_vowel or (len(t) == 3 and not all_caps_name)


def _fmt_initials(tokens: list[str]) -> str:
    letters = "".join(t.replace(".", "") for t in tokens)
    return "".join(f"{c}." for c in letters)


def _fix_case(tok: str) -> str:
    upper_word = tok.isupper() and len(tok) > 1 and any(c in _VOWELS for c in tok) and "." not in tok
    if upper_word or (tok.islower() and len(tok) > 1 and tok not in _SURNAME_PARTICLES):
        return "-".join(p[:1].upper() + p[1:].lower() for p in tok.split("-"))
    return tok


def _normalize_given(tokens: list[str], all_caps_name: bool = False) -> str:
    out: list[str] = []
    run: list[str] = []
    for tok in tokens:
        if _is_initials(tok, all_caps_name):
            run.append(tok)
            continue
        if run:
            out.append(_fmt_initials(run))
            run = []
        out.append(_fix_case(tok))
    if run:
        out.append(_fmt_initials(run))
    return " ".join(out)


def canonical_author(raw: str | None) -> str | None:
    """Return the canonical "Surname, Given" form, or None for junk values."""
    if is_junk_author(raw):
        return None
    name = collapse_ws(nfc(str(raw)).replace("_", " "))
    name = re.sub(r"\s*\((?:auteur|author|ed\.?|éd\.?|trad\.?|translator)\)\s*$", "", name, flags=re.I)
    # Spaces after dots: "J.R.R.Tolkien" -> "J.R.R. Tolkien"
    name = re.sub(r"(?<=[A-Z]\.)(?=[A-Z][a-z])", " ", name)
    if any("぀" <= ch <= "鿿" or "가" <= ch <= "힯" for ch in name):
        return name  # CJK names: keep as written
    all_caps = name.isupper()

    suffix = ""
    if "," in name:
        surname, _, given = name.partition(",")
        given_tokens = given.split()
        if given_tokens and given_tokens[-1].lower().strip(",") in _SUFFIXES:
            suffix = given_tokens.pop().strip(",")
        if not given_tokens:
            return _fix_case(surname.strip()) + (f", {suffix}" if suffix else "")
        surname_tokens = surname.split()
        trailing = []
        while given_tokens and given_tokens[-1].lower() in _TRAILING_PARTICLES:
            trailing.insert(0, given_tokens.pop().lower())
        given_str = _normalize_given(given_tokens, all_caps)
    else:
        tokens = name.split()
        if tokens and tokens[-1].lower().strip(",") in _SUFFIXES and len(tokens) > 2:
            suffix = tokens.pop().strip(",")
        if len(tokens) == 1:
            return _fix_case(tokens[0]) + (f", {suffix}" if suffix else "")
        # Surname = last token + preceding particles.
        i = len(tokens) - 1
        while i - 1 > 0 and tokens[i - 1].lower() in _SURNAME_PARTICLES:
            i -= 1
        surname_tokens, given_tokens = tokens[i:], tokens[:i]
        trailing = []
        while surname_tokens and surname_tokens[0] in _TRAILING_PARTICLES and len(surname_tokens) > 1:
            trailing.append(surname_tokens.pop(0))
        given_str = _normalize_given(given_tokens, all_caps)

    surname_str = " ".join(
        t if t.lower() in _SURNAME_PARTICLES and t.islower() else _fix_case(t) for t in surname_tokens
    )
    given_full = " ".join(x for x in [given_str, *trailing] if x)
    result = f"{surname_str}, {given_full}" if given_full else surname_str
    if suffix:
        result += f", {suffix}"
    return result


def display_name(canonical: str) -> str:
    """ "Tolkien, J.R.R." -> "J.R.R. Tolkien" (for prompts and display)."""
    parts = [p.strip() for p in canonical.split(",")]
    if len(parts) >= 2 and parts[1]:
        return f"{parts[1]} {parts[0]}" + (f" {parts[2]}" if len(parts) > 2 else "")
    return canonical


def author_key(name: str | None) -> str:
    """Comparison key, robust to punctuation, accents and order."""
    canon = canonical_author(name) if name else None
    return compact(canon) if canon else ""


def surname_translit_key(name: str | None) -> str:
    """Surname key insensitive to transliteration ("Dostoïevski" == "Dostoevsky")."""
    from epub_librarian.metadata.author_resolver import translit_key

    canon = canonical_author(name) if name else None
    return translit_key(canon.split(",")[0]) if canon else ""


def surname_key(name: str | None) -> str:
    canon = canonical_author(name) if name else None
    return compact(canon.split(",")[0]) if canon else ""


def authors_match(a: str | None, b: str | None) -> bool:
    """Same surname and compatible given names ("Asimov, Isaac" ~ "Asimov, I.")."""
    ca, cb = canonical_author(a), canonical_author(b)
    if not ca or not cb:
        return False
    if compact(ca) == compact(cb):
        return True
    from epub_librarian.metadata.author_resolver import _given_compatible, translit_key

    sa, _, ga = ca.partition(",")
    sb, _, gb = cb.partition(",")
    if compact(sa) != compact(sb) and translit_key(sa) != translit_key(sb):  # Dostoïevski ~ Dostoevsky
        return False
    return _given_compatible(ga.split(",")[0], gb.split(",")[0])


def normalize_author_list(names: list[str]) -> list[str]:
    out: list[str] = []
    keys: set[str] = set()
    for raw in names:
        raw = re.sub(r"\s+et\s+al\.?\s*$", "", raw or "", flags=re.I)
        for part in split_authors(raw):
            canon = canonical_author(part)
            if canon and compact(canon) not in keys:
                keys.add(compact(canon))
                out.append(canon)
    return out
