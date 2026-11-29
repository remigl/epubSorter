"""Writing corrected metadata into the books (EPUB, PDF) — atomic, verified and reversible.

* EPUB: only the OPF package document is replaced. The archive is rebuilt in a temporary file,
  every other entry is checked (same CRC-32), then the file is atomically swapped. The original
  OPF is kept in the journal: undo puts it back.
* PDF: *incremental update* (an Info / XMP update appended at the end of the file). The
  original bytes are never touched; undo cuts the file back to its original size, which restores
  it byte for byte.
* Skipped: DRM-protected EPUBs, encrypted or digitally signed PDFs, invalid XML.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.config.settings import AppConfig
from epub_librarian.core.errors import FileOperationError
from epub_librarian.core.models import Classification, EpubMetadata
from epub_librarian.core.text import compact, fold
from epub_librarian.metadata.authors import normalize_author_list
from epub_librarian.metadata.isbn import normalize_isbn


class MetadataWriteSkipped(FileOperationError):
    """The file is deliberately left as is (DRM, signature, encryption...)."""


@dataclass
class MetadataUpdate:
    title: str | None = None
    authors: list[str] = field(default_factory=list)  # canonical "Surname, Given"
    language: str | None = None
    series: str | None = None
    series_index: float | None = None
    subjects: list[str] = field(default_factory=list)  # added if missing
    isbn: str | None = None
    # Explicit corrections made by the user in the library: the language is replaced (otherwise
    # only a missing language is added) and outdated genre subjects are removed.
    replace_language: bool = False
    remove_subjects: list[str] = field(default_factory=list)

    @classmethod
    def from_classification(
        cls, c: Classification, taxonomy: Taxonomy, config: AppConfig
    ) -> "MetadataUpdate":
        conf = config.confidence
        series = c.series if c.series and c.confidences.get("series", 0.0) >= conf.series else None
        index = None
        if (
            series
            and c.series_number is not None
            and c.confidences.get("series_number", 0.0) >= conf.series_number
        ):
            index = c.series_number
        subjects: list[str] = []
        if config.metadata.add_genre_subject:
            label = taxonomy.genre_label(c.book_type, c.genre) or taxonomy.type_label(c.book_type)
            if label:
                subjects.append(label)
            subjects += [s for s in c.subgenres[:2] if s and fold(s) != fold(label or "")]
        return cls(
            title=c.title, authors=list(c.authors), language=c.language, series=series, series_index=index,
            subjects=subjects, isbn=normalize_isbn(c.isbn) if c.isbn else None,
        )  # fmt: skip


def diff(meta: EpubMetadata | None, upd: MetadataUpdate) -> list[str]:
    """Human readable list of what would change ([] = nothing to write)."""
    if meta is None:
        return []
    out = []
    if upd.title and (meta.title or "").strip() != upd.title:
        out.append("titre")
    if upd.authors and [compact(a) for a in normalize_author_list(meta.authors)] != [
        compact(a) for a in upd.authors
    ]:
        out.append("auteur")
    elif upd.authors and meta.authors and any("," in a for a in meta.authors):
        out.append("auteur")  # written "Nom, Prénom": rewrite as "Prénom Nom"
    if upd.language and (
        not meta.language or (upd.replace_language and fold(meta.language) != fold(upd.language))
    ):
        out.append("langue")
    if upd.series and (fold(meta.series) != fold(upd.series) or meta.series_index != upd.series_index):
        out.append("série")
    have = {fold(s) for s in meta.subjects}
    removed = {fold(s) for s in upd.remove_subjects} - {fold(s) for s in upd.subjects}
    if any(fold(s) not in have for s in upd.subjects) or have & removed:
        out.append("genre")
    if upd.isbn and normalize_isbn(meta.isbn) != upd.isbn:
        out.append("ISBN")
    return out


@dataclass
class WriteResult:
    format: str
    backup: bytes  # EPUB: original OPF ; PDF: empty (the original is a prefix of the file)
    backup_name: str  # EPUB: OPF path inside the archive
    original_size: int
    original_sha: str
    new_size: int
    new_sha: str
    changed: list[str]


def write_metadata(path: str, meta: EpubMetadata | None, upd: MetadataUpdate) -> WriteResult | None:
    """Returns None when there is nothing to change."""
    changes = diff(meta, upd)
    if not changes:
        return None
    if path.lower().endswith(".pdf"):
        from epub_librarian.writer.pdf import write_pdf_metadata

        return write_pdf_metadata(path, upd, changes)
    from epub_librarian.writer.epub import write_epub_metadata

    return write_epub_metadata(path, upd, changes)


def restore_metadata(path: str, fmt: str, backup: bytes, backup_name: str, original_size: int,
                     original_sha: str, expected_sha: str | None) -> None:  # fmt: skip
    if fmt == "pdf":
        from epub_librarian.writer.pdf import restore_pdf

        restore_pdf(path, original_size, original_sha, expected_sha)
    else:
        from epub_librarian.writer.epub import restore_epub

        restore_epub(path, backup_name, backup, expected_sha)
