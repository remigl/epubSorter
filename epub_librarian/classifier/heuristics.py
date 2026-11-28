"""Deterministic candidates (no LLM): embedded metadata (EPUB / PDF), file name, subjects, ISBN..."""

from __future__ import annotations

import os
from collections import Counter

from epub_librarian.classifier.fusion import Candidate
from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.core.models import BookFile
from epub_librarian.metadata.authors import normalize_author_list
from epub_librarian.metadata.filename_parser import parse_filename
from epub_librarian.metadata.language import normalize_language
from epub_librarian.metadata.series import parse_series
from epub_librarian.metadata.titles import clean_title, is_junk_title, split_subtitle, strip_author_from_title

Fields = dict[str, list[Candidate]]

FIELDS = ["title", "authors", "type", "genre", "series", "series_number", "language", "isbn"]


def empty_fields() -> Fields:
    return {k: [] for k in FIELDS}


def metadata_is_sufficient(book: BookFile) -> bool:
    m = book.metadata
    if m is None:
        return False
    title = clean_title(m.title)
    return bool(title and not is_junk_title(title, book.path) and normalize_author_list(m.authors))


def heuristic_candidates(
    book: BookFile, taxonomy: Taxonomy, known_surnames: set[str] | None = None
) -> tuple[Fields, dict]:
    f = empty_fields()
    extra: dict = {"subtitle": None, "subject_hits": []}
    m = book.metadata
    fname = parse_filename(book.path, known_surnames)
    # PDF metadata are often junk ("Microsoft Word - ...", author "Administrator"): trusted less.
    k = 0.8 if (m is not None and m.format == "pdf") else 1.0

    opf_authors = normalize_author_list(m.authors) if m else []
    if opf_authors:
        f["authors"].append(Candidate(opf_authors, 0.88 * k, "epub"))
    if fname.authors:
        f["authors"].append(Candidate(fname.authors, fname.author_confidence, "filename"))

    # ---- title (+ series embedded in the title)
    if m and m.title:
        t = clean_title(m.title)
        if t and not is_junk_title(t, book.path):
            t = strip_author_from_title(t, opf_authors or fname.authors)
            info = parse_series(t)
            if info and info.title:
                if info.name:
                    f["series"].append(Candidate(info.name, info.confidence, "epub-title"))
                f["series_number"].append(Candidate(info.number, info.confidence, "epub-title"))
                t = info.title
            elif info and info.name and info.marker in ("keyword", "hash", "paren"):
                # "Dune - Tome 1": the title is the series name
                f["series"].append(Candidate(info.name, info.confidence, "epub-title"))
                f["series_number"].append(Candidate(info.number, info.confidence, "epub-title"))
                t = info.name
            main, sub = split_subtitle(t)
            extra["subtitle"] = m.subtitle or sub
            same_as_file = (
                os.path.splitext(book.filename)[0].strip().lower() == (m.title or "").strip().lower()
            )
            f["title"].append(Candidate(main, (0.7 if same_as_file else 0.85) * k, "epub"))
    if fname.title:
        f["title"].append(Candidate(fname.title, fname.title_confidence, "filename"))

    # ---- series from metadata / file name
    if m and m.series:
        f["series"].append(Candidate(m.series.strip(), 0.92, "epub"))
        if m.series_index is not None:
            f["series_number"].append(Candidate(float(m.series_index), 0.92, "epub"))
    if fname.series:
        f["series"].append(Candidate(fname.series, fname.series_confidence, "filename"))
    if fname.series_number is not None:
        f["series_number"].append(
            Candidate(fname.series_number, max(fname.series_confidence, 0.35), "filename")
        )

    # ---- language / isbn
    if m and m.language:
        lang = normalize_language(m.language)
        if lang:
            f["language"].append(Candidate(lang, 0.9 * k, "epub"))
    if m and m.isbn:
        f["isbn"].append(Candidate(m.isbn, 0.97 if k == 1.0 else 0.9, "epub"))
    elif fname.isbn:
        f["isbn"].append(Candidate(fname.isbn, 0.8, "filename"))

    # ---- type / genre from subjects ("FICTION / Fantasy / Epic", "Science-fiction", "Policier"...)
    votes: Counter[tuple[str, str]] = Counter()
    type_votes: Counter[str] = Counter()
    for subj in m.subjects if m else []:
        hit = taxonomy.resolve_genre(subj)
        if hit:
            votes[hit] += 1
            extra["subject_hits"].append(subj)
        else:
            t = taxonomy.resolve_type(subj)
            if t and t != "unknown":
                type_votes[t] += 1
    if votes:
        (tid, gid), n = votes.most_common(1)[0]
        total = sum(votes.values())
        agreement = n / total
        conf = min(0.88, 0.72 + 0.05 * (n - 1)) * (0.6 + 0.4 * agreement) * k
        f["genre"].append(Candidate(gid, round(conf, 3), "subjects"))
        f["type"].append(Candidate(tid, round(min(0.85, conf + 0.05), 3), "subjects"))
    for tid, n in type_votes.items():
        f["type"].append(Candidate(tid, min(0.75, 0.55 + 0.1 * (n - 1)), "subjects"))
    return f, extra
