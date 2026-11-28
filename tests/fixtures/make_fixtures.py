"""Regenerate the synthetic EPUBs of tests/fixtures/epub (run: python tests/fixtures/make_fixtures.py)."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))

from epub_librarian.epub.synthetic import make_epub  # noqa: E402
from epub_librarian.pdf.synthetic import make_pdf  # noqa: E402

PDF_FIXTURES = {
    "valid.pdf": dict(title="Le Comte de Monte-Cristo", author="Alexandre Dumas", keywords="Roman; Aventure"),
    "word_junk.pdf": dict(title="Microsoft Word - doc1.doc", author="Administrator"),
    "no_metadata.pdf": dict(title=None, author=None),
    "scanned.pdf": dict(title=None, author=None, scanned=True),
    "corrupted.pdf": dict(corrupt=True),
}

FIXTURES = {
    "valid_epub3.epub": dict(
        title="Fondation",
        authors=["Isaac Asimov"],
        isbn="9782070360536",
        series="Fondation",
        series_index=1,
        subjects=["Science-fiction"],
        description="Un empire galactique s'effondre.",
    ),
    "valid_epub2.epub": dict(
        epub3=False, title="Dune", authors=["Frank Herbert"], language="en", subjects=["Science Fiction"]
    ),
    "no_metadata.epub": dict(no_metadata=True),
    "no_title.epub": dict(title=None, authors=["Victor Hugo"]),
    "no_author.epub": dict(title="Les Misérables", authors=[]),
    "special_chars.epub": dict(
        title='Qui a peur de: "Virginia Woolf"? <Acte I> | Version*', authors=["Edward Albee"]
    ),
    "long_title.epub": dict(title="Un titre " + "vraiment très long " * 20, authors=["Jean Dupont"]),
    "series_in_title.epub": dict(
        title="Le Seigneur des Anneaux, tome 1 : La Communauté de l'Anneau", authors=["J.R.R. Tolkien"]
    ),
    "IMG_3847.epub": dict(title="IMG_3847", authors=[], subjects=[]),
    "corrupted_zip.epub": dict(corrupt="zip"),
    "truncated.epub": dict(corrupt="truncated"),
    "no_container.epub": dict(corrupt="no_container", title="Sans container", authors=["Anonyme Inconnu"]),
    "xml_entities.epub": dict(corrupt="entities", title="Entités XML"),
}


def main() -> None:
    out = HERE / "epub"
    if out.exists():
        shutil.rmtree(out)
    for name, kw in FIXTURES.items():
        make_epub(out / name, chapter_count=3, chapter_paragraphs=4, **kw)
    shutil.copy(out / "valid_epub3.epub", out / "valid_epub3_copy.epub")  # exact duplicate
    pdf_out = HERE / "pdf"
    if pdf_out.exists():
        shutil.rmtree(pdf_out)
    for name, kw in PDF_FIXTURES.items():
        make_pdf(pdf_out / name, page_count=4, **kw)
    print(f"{len(list(out.glob('*.epub')))} EPUB and {len(list(pdf_out.glob('*.pdf')))} PDF fixtures written")


if __name__ == "__main__":
    main()
