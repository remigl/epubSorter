"""Volumes of the same work stay together.

The LLM analyses each file on its own and may hesitate between two genres for the volumes of one
series ("Watchmen" 01..12: "Bande dessinée" for some, "Science-Fiction" for others). Books of the
same series (or with the same title and author) are grouped and get the genre chosen by the
group: weighted vote on confidence, a choice confirmed by the user wins.

Volumes named "01 - Watchmen", "Watchmen 02"... without any series metadata are also recognised
as a series, so that names and metadata keep the volume number.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable

from epub_librarian.classifier.fusion import combine_final
from epub_librarian.core.models import BookFile, Classification
from epub_librarian.core.text import fold
from epub_librarian.metadata.authors import surname_translit_key
from epub_librarian.metadata.series import split_volume, strip_end_volume
from epub_librarian.metadata.titles import clean_title, title_key


def _base_title(title: str | None) -> tuple[str, float | None]:
    """ "Les possédés II" -> ("Les possédés", 2). Only for titles of 2+ words: "Richard III" or
    "Henri IV" are titles, not volume 3 / 4 of "Richard" / "Henri"."""
    base, n = strip_end_volume(title)
    if n is not None and len(base.split()) >= 2:
        return base, n
    return title or "", None


def _key(c: Classification) -> tuple[str, str, str] | None:
    if not c.authors or not (c.series or c.title):
        return None
    author = surname_translit_key(c.authors[0])
    if c.series:
        return ("series", fold(c.series), author)
    return ("title", title_key(_base_title(c.title)[0]), author)


def _hint_from_name(path: str) -> float | None:
    import os

    return split_volume(clean_title(os.path.splitext(os.path.basename(path))[0]) or "")[1]


Shelf = Callable[[str, "str | None"], "str | None"]


def _identity_shelf(book_type: str, genre: str | None) -> str:
    return f"{book_type}/{genre}"


def _gconf(c: Classification) -> float:
    return 1.0 if c.user_edited else (c.confidences.get("genre", c.confidence) or 0.1)


def _vote(c: Classification) -> float:
    return 10.0 if c.user_edited else _gconf(c)  # a choice confirmed by the user wins


def _realign(c: Classification, target: tuple[str, str | None], conf: float, note: str) -> Classification:
    new = Classification.from_dict(c.to_dict())
    new.book_type, new.genre = target
    new.confidences["genre"] = new.confidences["type"] = conf
    new.warnings.append(note)
    return new


def _recompute(new: Classification, old: Classification) -> None:
    """Placement confidence with the new genre (missing scores: unchanged)."""
    conf = {k: new.confidences.get(k, old.confidence) for k in ("title", "authors", "type", "genre")}
    weights = {"title": 1.0, "authors": 1.0, "type": 1.0, "genre": 1.0 if new.genre else 0.0}
    new.confidence = combine_final(conf, weights)


def harmonize(
    books: list[BookFile],
    classifications: dict[str, Classification],
    shelf: Shelf | None = None,
    *,
    author_consistency: bool = True,
) -> dict[str, Classification]:
    """Votes are cast on *folders* (``shelf``): Fantasy and Science-Fiction volumes that land in
    the same "Imaginaire" folder are not in conflict; only books that would be split up move."""
    shelf_of: Shelf = shelf or _identity_shelf
    out = dict(classifications)
    valid = [b for b in books if b.is_valid and b.sha256 in classifications]
    groups: dict[tuple[str, str, str], dict[str, BookFile]] = defaultdict(dict)
    for b in valid:
        k = _key(classifications[b.sha256])
        if k is not None:
            groups[k].setdefault(b.sha256, b)  # one vote per distinct file content

    # What each author usually writes (per folder), from distinct files.
    prior: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    best_of: dict[str, dict[str, tuple[float, tuple[str, str | None]]]] = defaultdict(dict)
    seen: set[str] = set()
    for b in valid:
        c = classifications[b.sha256]
        if b.sha256 in seen or not c.authors or c.book_type == "unknown":
            continue
        seen.add(b.sha256)
        a = surname_translit_key(c.authors[0])
        f = shelf_of(c.book_type, c.genre) or ""
        prior[a][f] += _gconf(c)
        if best_of[a].get(f, (-1.0, None))[0] < _gconf(c):
            best_of[a][f] = (_gconf(c), (c.book_type, c.genre))

    grouped: set[str] = set()
    for key, members in groups.items():
        if len(members) < 2:
            continue
        grouped.update(members)
        cls = {sha: out[sha] for sha in members}
        votes: dict[str, float] = defaultdict(float)
        rep: dict[str, tuple[float, tuple[str, str | None]]] = {}
        for c in cls.values():
            if c.book_type == "unknown":
                continue
            f = shelf_of(c.book_type, c.genre) or ""
            votes[f] += _vote(c)
            if rep.get(f, (-1.0, None))[0] < _gconf(c):
                rep[f] = (_gconf(c), (c.book_type, c.genre))
        author_prior = prior.get(key[2], {})
        total = sum(author_prior.values()) or 1.0
        for f in list(votes):
            votes[f] += 0.5 * author_prior.get(f, 0.0) / total
        winner = max(votes.items(), key=lambda kv: kv[1])[0] if votes else None

        # Volumes without series metadata ("01 - Watchmen", "Les possédés" + "Les possédés II"):
        # numbers from the titles, then from the file names.
        hints: dict[str, float | None] = {}
        base_title = None
        if key[0] == "title":
            for sha, b in members.items():
                c = cls[sha]
                base, n = _base_title(c.title)
                base_title = base_title or base
                if n is None:
                    n = c.series_number if c.series_number is not None else _hint_from_name(b.path)
                hints[sha] = n
            numbers = [h for h in hints.values() if h is not None]
            if len(numbers) != len(members) or len(set(numbers)) != len(numbers):
                hints = {}

        for sha, c in cls.items():
            new = c
            if winner is not None and shelf_of(c.book_type, c.genre) != winner and not c.user_edited:
                conf, target = rep[winner]
                new = _realign(
                    c, target, conf, f"Genre aligné sur les autres tomes de « {c.series or c.title} »"
                )
            if hints and not c.series:
                if new is c:
                    new = Classification.from_dict(c.to_dict())
                new.title = base_title or c.title
                new.series, new.series_number = new.title, hints[sha]
                new.confidences["series"] = new.confidences["series_number"] = 0.9
                new.warnings.append(
                    f"Tome {hints[sha]:g} de « {new.title} » (déduit des titres / noms de fichiers)"
                )
            if new is not c:
                if (new.book_type, new.genre) != (c.book_type, c.genre):
                    _recompute(new, c)
                out[sha] = new

    if author_consistency:
        _align_on_author(valid, out, grouped, prior, best_of, shelf_of)
    return out


# A single book is moved to its author's usual folder only when the author has enough other books,
# nearly all in one folder, and the book's own genre is not certain.
AUTHOR_MIN_OTHERS = 3
AUTHOR_MIN_SHARE = 0.8
AUTHOR_MAX_OWN_CONF = 0.97


def _align_on_author(
    valid: list[BookFile],
    out: dict[str, Classification],
    grouped: set[str],
    prior: dict[str, dict[str, float]],
    best_of: dict[str, dict[str, tuple[float, tuple[str, str | None]]]],
    shelf_of: Shelf,
) -> None:
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    seen: set[str] = set()
    for b in valid:
        c = out[b.sha256]
        if b.sha256 in seen or not c.authors or c.book_type == "unknown":
            continue
        seen.add(b.sha256)
        counts[surname_translit_key(c.authors[0])][shelf_of(c.book_type, c.genre) or ""] += 1
    done: set[str] = set()
    for b in valid:
        c = out[b.sha256]
        if b.sha256 in done or b.sha256 in grouped or c.user_edited or not c.authors:
            continue
        done.add(b.sha256)
        if c.book_type == "unknown" or _gconf(c) >= AUTHOR_MAX_OWN_CONF:
            continue
        a = surname_translit_key(c.authors[0])
        own = shelf_of(c.book_type, c.genre) or ""
        others = dict(counts[a])
        others[own] -= 1
        n_others = sum(others.values())
        if n_others < AUTHOR_MIN_OTHERS:
            continue
        # Weighted share (confidence of the other books) in their main folder.
        weights = dict(prior[a])
        weights[own] = max(0.0, weights.get(own, 0.0) - _gconf(c))
        total = sum(weights.values())
        if total <= 0:
            continue
        main, w = max(weights.items(), key=lambda kv: kv[1])
        if main == own or w / total < AUTHOR_MIN_SHARE or others.get(main, 0) < AUTHOR_MIN_OTHERS:
            continue
        conf, target = best_of[a][main]
        new = _realign(
            c,
            target,
            min(conf, 0.9),
            f"Genre aligné sur les autres livres de l'auteur ({others[main]} livres dans « {main} »)",
        )
        _recompute(new, c)
        out[b.sha256] = new
