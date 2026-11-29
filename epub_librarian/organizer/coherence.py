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


def harmonize(books: list[BookFile], classifications: dict[str, Classification]) -> dict[str, Classification]:
    out = dict(classifications)
    groups: dict[tuple[str, str, str], dict[str, BookFile]] = defaultdict(dict)
    for b in books:
        c = classifications.get(b.sha256)
        if c is None or not b.is_valid:
            continue
        k = _key(c)
        if k is not None:
            groups[k].setdefault(b.sha256, b)  # one vote per distinct file content
    # What each author usually writes: breaks ties inside a group ("Les possédés" I: Fantasy?
    # II: Littérature générale -> Dostoïevski's other books decide).
    prior: dict[str, dict[tuple[str, str | None], float]] = defaultdict(lambda: defaultdict(float))
    for b in books:
        c = classifications.get(b.sha256)
        if c is not None and c.authors and c.book_type != "unknown" and b.is_valid:
            prior[surname_translit_key(c.authors[0])][(c.book_type, c.genre)] += c.confidences.get(
                "genre", c.confidence
            )

    for key, members in groups.items():
        if len(members) < 2:
            continue
        cls = {sha: classifications[sha] for sha in members}
        votes: dict[tuple[str, str | None], float] = defaultdict(float)
        for c in cls.values():
            if c.book_type == "unknown":
                continue
            weight = 10.0 if c.user_edited else c.confidences.get("genre", c.confidence) or 0.1
            votes[(c.book_type, c.genre)] += weight
        author_prior = prior.get(key[2], {})
        total = sum(author_prior.values()) or 1.0
        for k in list(votes):
            votes[k] += 0.5 * author_prior.get(k, 0.0) / total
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

        group_genre_conf = max(
            (
                1.0 if c.user_edited else c.confidences.get("genre", c.confidence)
                for c in cls.values()
                if (c.book_type, c.genre) == winner
            ),  # fmt: skip
            default=0.0,
        )
        for sha, c in cls.items():
            changed = False
            new = Classification.from_dict(c.to_dict())
            if winner and (c.book_type, c.genre) != winner and not c.user_edited:
                new.book_type, new.genre = winner
                new.confidences["genre"] = new.confidences["type"] = group_genre_conf
                new.warnings.append(f"Genre aligné sur les autres tomes de « {c.series or c.title} »")
                changed = True
            if hints and not c.series:
                new.title = base_title or c.title
                new.series, new.series_number = new.title, hints[sha]
                new.confidences["series"] = new.confidences["series_number"] = 0.9
                new.warnings.append(
                    f"Tome {hints[sha]:g} de « {new.title} » (déduit des titres / noms de fichiers)"
                )
                changed = True
            if changed:
                if new.genre != c.genre or new.book_type != c.book_type:
                    # Recompute the placement confidence with the group's genre (missing scores: unchanged).
                    conf = {
                        k: new.confidences.get(k, c.confidence) for k in ("title", "authors", "type", "genre")
                    }
                    weights = {"title": 1.0, "authors": 1.0, "type": 1.0, "genre": 1.0 if new.genre else 0.0}
                    new.confidence = combine_final(conf, weights)
                out[sha] = new
    return out
