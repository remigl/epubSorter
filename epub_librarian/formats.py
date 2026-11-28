"""One entry point per operation, whatever the book format (EPUB, PDF)."""

from __future__ import annotations

import os

from epub_librarian.core.models import EpubMetadata
from epub_librarian.epub.reader import read_epub_cover, read_epub_metadata
from epub_librarian.epub.samples import Samples, build_samples, full_text_chunks

FORMATS = {"epub": ".epub", "pdf": ".pdf"}
SUPPORTED_EXTENSIONS = tuple(FORMATS.values())


def extension_of(path: str) -> str:
    return os.path.splitext(path)[1].lower()


def is_pdf(path: str) -> bool:
    return extension_of(path) == ".pdf"


def extensions_for(formats: list[str] | None) -> tuple[str, ...]:
    if not formats:
        return SUPPORTED_EXTENSIONS
    return tuple(FORMATS[f] for f in formats if f in FORMATS) or SUPPORTED_EXTENSIONS


def read_metadata(path: str) -> EpubMetadata:
    if is_pdf(path):
        from epub_librarian.pdf.reader import read_pdf_metadata

        return read_pdf_metadata(path)
    return read_epub_metadata(path)


def read_cover(path: str) -> bytes | None:
    if is_pdf(path):
        from epub_librarian.pdf.reader import read_pdf_cover

        return read_pdf_cover(path)
    return read_epub_cover(path)


def samples(path: str, budget_chars: int = 6000) -> Samples:
    if is_pdf(path):
        from epub_librarian.pdf.reader import pdf_samples

        return pdf_samples(path, budget_chars)
    return build_samples(path, budget_chars)


def text_chunks(path: str, chunk_chars: int = 4000, max_chunks: int = 6) -> list[str]:
    if is_pdf(path):
        from epub_librarian.pdf.reader import pdf_text_chunks

        return pdf_text_chunks(path, chunk_chars, max_chunks)
    return full_text_chunks(path, chunk_chars, max_chunks)
