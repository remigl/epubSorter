"""One author = one folder, whatever the spelling used by each book.

"Dostoïevski, Fiodor", "Dostoievski, Fédor", "Dostoevsky, Fyodor", "Dostoyevsky, F.",
"Dostojewski, Fjodor" and "Dostoïevski" are the same person. Books of a library are grouped
by a transliteration-insensitive key, then every variant is replaced by the spelling most used
in the library (or the one chosen by the user). Different people who share a surname
("Brontë, Charlotte" / "Brontë, Emily") are kept apart thanks to their given names.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from epub_librarian.core.text import compact, fold

# Applied in order to a folded (lowercase, accent-free) name. They erase the usual differences
# between French / English / German transliterations of Russian, Greek, Chinese... names.
_TRANSLIT = [
    (r"tch", "ch"), (r"tsch", "ch"), (r"sch", "sh"), (r"kh", "h"), (r"ck", "k"), (r"ph", "f"),
    (r"w", "v"), (r"j", "i"), (r"y", "i"), (r"ou", "u"), (r"ii", "i"),
    (r"[ie]o", "e"), (r"ie", "e"), (r"ei", "e"), (r"ae", "e"), (r"oe", "e"), (r"ue", "u"),
    (r"(.)\1", r"\1"),  # doubled letters
    (r"(ski|skij|skii|sky)$", "ski"), (r"(of|ov|ow|off)$", "ov"),
]  # fmt: skip


def translit_key(name: str | None) -> str:
    s = fold(name).replace(" ", "")
    for pattern, rep in _TRANSLIT:
        s = re.sub(pattern, rep, s)
    return s


def _split(canonical: str) -> tuple[str, str, str]:
    """ "Dumas, Alexandre, fils" -> ("Dumas", "Alexandre", "fils")."""
    parts = [p.strip() for p in canonical.split(",")]
    return parts[0], (parts[1] if len(parts) > 1 else ""), (fold(parts[2]) if len(parts) > 2 else "")


def _given_compatible(a: str, b: str) -> bool:
    """ "Fiodor" ~ "Fyodor" ~ "Fédor" ~ "F." ~ "" ; "Charlotte" !~ "Emily" ; "Isaac" !~ "Janet"."""
    ta, tb = fold(a).split(), fold(b).split()
    if not ta or not tb:
        return True
    fa, fb = ta[0], tb[0]
    ka, kb = translit_key(fa), translit_key(fb)
    ratio = max(SequenceMatcher(None, fa, fb).ratio(), SequenceMatcher(None, ka, kb).ratio())
    if fa[0] != fb[0]:  # "Iouri" / "Youri" / "Juri": only when the names are really close
        return ka == kb or ratio >= 0.75
    if len(fa) <= 2 or len(fb) <= 2:  # an initial
        return True
    return ka == kb or ratio >= 0.6


def _surnames_close(a: str, b: str) -> bool:
    ka, kb = translit_key(a), translit_key(b)
    if ka == kb:
        return True
    if min(len(ka), len(kb)) < 5:  # short names: exact key only ("Hugo" vs "Hugues"...)
        return False
    return SequenceMatcher(None, ka, kb).ratio() >= 0.86


@dataclass
class AuthorGroup:
    canonical: str
    variants: Counter[str] = field(default_factory=Counter)
    user_choice: bool = False

    @property
    def merged(self) -> bool:
        return len(self.variants) > 1


def _preferred(variants: Counter[str]) -> str:
    """Most used spelling; on a tie, the most complete one (full given name, diacritics)."""

    def score(v: str) -> tuple:
        _, given, _ = _split(v)
        return (
            variants[v],
            len(given.replace(".", "")) > 2,  # full given name rather than initials
            sum(1 for ch in v if ord(ch) > 127) > 0,  # keeps "Dostoïevski" over "Dostoievski"
            -len(given.split()),  # "Fiodor" rather than "Fiodor Mikhaïlovitch"
            sum(1 for ch in v if ord(ch) > 127),
            -len(v),
            v,
        )

    return max(variants, key=score)


def resolve_authors(
    usage: Counter[str], user_aliases: dict[str, str] | None = None
) -> tuple[dict[str, str], list[AuthorGroup]]:
    """``usage``: canonical author -> number of books. Returns (variant -> chosen name, groups).

    ``user_aliases``: compact(variant) -> name chosen by the user (always wins).
    """
    user_aliases = user_aliases or {}
    names = sorted(usage, key=lambda n: (-usage[n], n))
    # Bucket by the first letters of the transliterated surname to stay fast on big libraries.
    buckets: dict[str, list[str]] = defaultdict(list)
    for n in names:
        buckets[translit_key(_split(n)[0])[:3]].append(n)

    groups: list[AuthorGroup] = []
    for members in buckets.values():
        local: list[AuthorGroup] = []
        for n in members:
            s, g, suffix = _split(n)
            for grp in local:
                gs, _, gsuffix = _split(next(iter(grp.variants)))
                # compare with every given name of the group: "F." must not glue "Fiodor" and "Fanny"
                if (
                    suffix == gsuffix  # "Dumas, Alexandre" (père) and "Dumas, Alexandre, fils" are two people
                    and _surnames_close(s, gs)
                    and all(_given_compatible(g, _split(v)[1]) for v in grp.variants)
                ):
                    grp.variants[n] += usage[n]
                    break
            else:
                local.append(AuthorGroup(canonical=n, variants=Counter({n: usage[n]})))
        groups += local

    mapping: dict[str, str] = {}
    for grp in groups:
        chosen = next((user_aliases[compact(v)] for v in grp.variants if compact(v) in user_aliases), None)
        grp.canonical = chosen or _preferred(grp.variants)
        grp.user_choice = chosen is not None
        for v in grp.variants:
            mapping[v] = grp.canonical
    # aliases pointing to a name that is not (yet) in the library
    for n in usage:
        if compact(n) in user_aliases:
            mapping[n] = user_aliases[compact(n)]
    groups.sort(key=lambda g: g.canonical.lower())
    return mapping, groups
