"""Duplicate detection. Nothing is ever deleted: groups are only *proposed* to the user.

* exact     : identical SHA-256
* isbn      : same valid ISBN
* title     : same normalised title + same author (or very similar title, same author)
* semantic  : a translation / other edition (original title given by the LLM matches)
* format    : the same book as EPUB and as PDF (kept both by default)
"""

from __future__ import annotations

import math
import os
from collections import defaultdict

from epub_librarian.config.settings import DuplicateSettings
from epub_librarian.core.models import BookFile, Classification, DuplicateGroup
from epub_librarian.core.text import similarity
from epub_librarian.metadata.authors import authors_match, surname_translit_key
from epub_librarian.metadata.series import volume_marks
from epub_librarian.metadata.titles import title_key


class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def quality_score(book: BookFile, library_root: str | None = None) -> float:
    """Higher is better: used to propose which copy to keep."""
    if not book.is_valid:
        return -100.0
    m = book.metadata
    assert m is not None
    s = 0.0
    if m.format == "pdf":
        s += 1.0 if m.has_text else -1.0  # a text PDF beats a scan
    else:
        s += 2.0 if (m.epub_version or "").startswith("3") else 0.0
    s += 2.0 if m.has_cover else 0.0
    s += 1.0 if m.isbn else 0.0
    s += 1.0 if m.description else 0.0
    s += 1.0 if m.authors else 0.0
    s += 0.5 if m.subjects else 0.0
    s += 0.5 if m.series else 0.0
    s += 0.5 if m.toc else 0.0
    s += min(2.0, math.log10(max(book.size, 1)) / 4)
    if library_root:
        root = os.path.normcase(os.path.abspath(library_root))
        if os.path.normcase(os.path.abspath(book.path)).startswith(root + os.sep):
            s += 3.0  # already organised: keep it in place
    return round(s, 3)


def _marks(b: BookFile, c: Classification) -> set[float]:
    """Volume numbers known for a file: title, file name, series index."""
    marks = volume_marks(c.title, os.path.splitext(os.path.basename(b.path))[0])
    if c.series_number is not None:
        marks.add(float(c.series_number))
    return marks


def _compatible(
    a: Classification, b: Classification, ma: set[float] | None = None, mb: set[float] | None = None
) -> bool:
    """Volumes 1 and 2 of a work are never duplicates ("Les possédés I" / "Les possédés II")."""
    if a.series_number is not None and b.series_number is not None and a.series_number != b.series_number:
        return False
    ma = ma if ma is not None else volume_marks(a.title)
    mb = mb if mb is not None else volume_marks(b.title)
    if ma and mb and not (ma & mb):
        return False
    return True


def detect_duplicates(
    books: list[BookFile],
    classifications: dict[str, Classification],
    settings: DuplicateSettings | None = None,
    library_root: str | None = None,
) -> list[DuplicateGroup]:
    settings = settings or DuplicateSettings()
    by_sha: dict[str, list[BookFile]] = defaultdict(list)
    for b in books:
        by_sha[b.sha256].append(b)

    uf = _UnionFind()
    edge_conf: dict[tuple[str, str], tuple[float, str]] = {}

    def link(a: str, b: str, conf: float, kind: str) -> None:
        if a == b:
            return
        if by_sha[a][0].format != by_sha[b][0].format and kind in ("title", "isbn"):
            kind = "format"  # the same book in EPUB and in PDF: usually both are wanted
        k = (min(a, b), max(a, b))
        if k not in edge_conf or edge_conf[k][0] < conf:
            edge_conf[k] = (conf, kind)
        uf.union(a, b)

    for sha in by_sha:
        uf.find(sha)

    if settings.detect_probable:
        shas = [s for s in by_sha if by_sha[s][0].is_valid and s in classifications]
        cls = {s: classifications[s] for s in shas}
        marks = {s: _marks(by_sha[s][0], cls[s]) for s in shas}
        # 1) ISBN
        by_isbn: dict[str, list[str]] = defaultdict(list)
        for s in shas:
            if cls[s].isbn:
                by_isbn[cls[s].isbn].append(s)
        for group in by_isbn.values():
            for other in group[1:]:
                first = cls[group[0]]
                # ISBNs in ebook metadata are often wrong (copied from another book): titles must agree too.
                close = similarity(first.title, cls[other].title) >= 0.6 or (
                    first.original_title and first.original_title == cls[other].original_title
                )
                if close and _compatible(first, cls[other], marks[group[0]], marks[other]):
                    link(group[0], other, 0.97, "isbn")
        # 2) same title + same author, then fuzzy titles inside the same surname bucket
        buckets: dict[str, list[str]] = defaultdict(list)
        for s in shas:
            c = cls[s]
            if c.title and c.authors:
                buckets[surname_translit_key(c.authors[0])].append(s)
        for members in buckets.values():
            for i, a in enumerate(members):
                ca = cls[a]
                keys_a = {title_key(ca.title)} | (
                    {title_key(ca.original_title)} if ca.original_title else set()
                )
                for b in members[i + 1 :]:
                    cb = cls[b]
                    if not authors_match(ca.authors[0], cb.authors[0]) or not _compatible(
                        ca, cb, marks[a], marks[b]
                    ):
                        continue
                    keys_b = {title_key(cb.title)} | (
                        {title_key(cb.original_title)} if cb.original_title else set()
                    )
                    if ca.language and cb.language and ca.language != cb.language:
                        if (keys_a & keys_b - {""}) or similarity(
                            ca.title, cb.title
                        ) >= settings.title_similarity:
                            link(a, b, 0.75, "semantic")  # probably a translation of the same work
                    elif title_key(ca.title) == title_key(cb.title):
                        link(a, b, 0.92, "title")
                    elif settings.use_original_title and keys_a & keys_b - {""}:
                        link(a, b, 0.85, "semantic")
                    elif similarity(ca.title, cb.title) >= settings.title_similarity:
                        link(a, b, 0.8, "title")

    groups: dict[str, list[str]] = defaultdict(list)
    for sha in by_sha:
        groups[uf.find(sha)].append(sha)

    result: list[DuplicateGroup] = []
    gid = 0
    for members in groups.values():
        paths = [b for s in members for b in by_sha[s]]
        if len(paths) < 2:
            continue
        gid += 1
        if len(members) == 1:
            kind, conf, reason = "exact", 1.0, "Fichiers strictement identiques (même empreinte SHA-256)"
        else:
            edges = [v for k, v in edge_conf.items() if k[0] in members and k[1] in members]
            conf = min(c for c, _ in edges) if edges else 0.8
            kinds = {k for _, k in edges}
            kind = next((k for k in ("isbn", "title", "semantic", "format") if k in kinds), "title")
            reason = {
                "isbn": "Même ISBN",
                "semantic": "Même œuvre : autre édition ou traduction probable (titre original ou titre proche)",
                "title": "Même titre et même auteur",
                "format": "Même livre dans un autre format (EPUB et PDF)",
            }[kind]
            if any(len(by_sha[s]) > 1 for s in members):
                reason += " — dont des copies identiques"
        best = max(paths, key=lambda b: (quality_score(b, library_root), -len(b.path), b.path))
        result.append(
            DuplicateGroup(
                group_id=gid,
                kind=kind,
                confidence=round(conf, 3),
                paths=sorted(b.path for b in paths),
                best_path=best.path,
                reason=reason,
            )  # fmt: skip
        )
    result.sort(key=lambda g: (-g.confidence, g.paths[0]))
    for i, g in enumerate(result, 1):
        g.group_id = i
    return result
