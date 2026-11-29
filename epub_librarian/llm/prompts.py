"""Prompts. The model only *describes* the book; it never decides about files."""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any

from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.core.models import BookFile
from epub_librarian.epub.samples import Samples

PROMPT_VERSION = 1


def system_prompt(taxonomy: Taxonomy) -> str:
    return f"""You are an expert librarian who identifies and classifies ebooks.
You receive data extracted from ONE ebook file, EPUB or PDF (metadata, file name, sometimes excerpts).
PDF metadata are often wrong (e.g. "Microsoft Word - doc1", author "Administrator"): trust the text more.
Answer with ONE JSON object and nothing else.

Rules:
- "title": the real title of THIS edition, in the book's language, without series marker,
  author name, file-name junk ("final", "IMG_", ISBN, "(French Edition)"...).
- "authors": real authors only (no translator / illustrator / publisher), as "First Last", spelled exactly as
  in the metadata when they are given (never translate or re-transliterate a name: "Dostoïevski" stays "Dostoïevski").
- "type" MUST be one of the type ids below; "genre" MUST be one of the genre ids of that type, or null.
  fiction = novels, short stories; nonfiction = essays, philosophy, history, science, biographies, self-help...;
  reference = ONLY dictionaries, encyclopedias, atlases, practical guides; comics / manga = graphic works.
  A classic essay (Nietzsche, Camus, Machiavel...) is nonfiction / philosophy, not reference nor fiction.
  Put finer labels (e.g. "Cyberpunk", "Space Opera", "Dystopie") in "subgenres", never in "genre".
- "series" and "series_number" only if the book belongs to a series; series_number is a number.
- "original_title": original title if the book is a translation, else null.
- "language": ISO 639-1 code (fr, en, de...).
- "confidence" and "field_confidence" are honest probabilities between 0 and 1.
  Use low values when you guess. Never invent: unknown -> null with a low confidence.
- "subgenres" and "topics": at most 3 short labels each.
- "reason": one short sentence in French (15 words max).
- Answer with compact JSON (no indentation, no extra keys).

Allowed types and genres:
{taxonomy.labels_for_prompt()}
"""


def _metadata_block(book: BookFile) -> dict[str, Any]:
    m = book.metadata
    parent = os.path.basename(os.path.dirname(book.path))
    block: dict[str, Any] = {"file_name": book.filename, "parent_folder": parent, "format": book.format}
    if m is None:
        return block
    block.update(
        {
            "title": m.title,
            "subtitle": m.subtitle,
            "authors": m.authors,
            "contributors": m.contributors[:5],
            "publisher": m.publisher,
            "date": m.date,
            "isbn": m.isbn,
            "language": m.language,
            "subjects": m.subjects[:15],
            "series": m.series,
            "series_index": m.series_index,
            "description": (m.description or "")[:1500] or None,
            "chapter_count": m.chapter_count,
            "page_count": m.page_count or None,
            "scanned_pdf_without_text": True if m.has_text is False else None,
        }
    )
    return {k: v for k, v in block.items() if v not in (None, [], "")}


def build_prompt(
    book: BookFile, level: int, samples: Samples | None = None, notes: list[str] | None = None
) -> str:
    meta = json.dumps(_metadata_block(book), ensure_ascii=False, indent=1)
    parts = [f"Analysis level {level}.", "Book file data:", meta]
    if samples is not None:
        if samples.toc:
            parts += ["Table of contents (first entries):", "\n".join(f"- {t}" for t in samples.toc[:40])]
        if samples.isbn:
            parts.append(f"ISBN found in the text: {samples.isbn}")
        if samples.beginning:
            parts += ["Beginning of the book:", samples.beginning]
        for i, p in enumerate(samples.passages, 1):
            parts += [f"Passage {i}:", p]
        for i, c in enumerate(samples.chapter_starts, 1):
            parts += [f"Start of another chapter ({i}):", c]
    if notes:
        parts += ["Notes taken while reading the whole book:", "\n".join(f"- {n}" for n in notes)]
    parts.append("Return the JSON object now.")
    return "\n\n".join(parts)


def notes_prompt(chunk: str, index: int, total: int) -> str:
    return (
        f"Excerpt {index}/{total} of a book. In 2 or 3 sentences (French), note the clues about its genre, "
        f'setting, era, main characters and themes. Answer as JSON: {{"notes": "..."}}\n\n{chunk}'
    )


def prompt_hash(system: str, prompt: str) -> str:
    h = hashlib.sha1(f"{PROMPT_VERSION}\n{system}\n{prompt}".encode("utf-8")).hexdigest()
    return h[:16]
