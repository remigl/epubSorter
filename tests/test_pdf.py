"""PDF support: reading, scanned / broken / encrypted files, naming, moves, cross-format duplicates."""

import os

import pytest

from epub_librarian.config.settings import AppConfig
from epub_librarian.core.errors import EpubError, FileOperationError
from epub_librarian.core.scanner import find_books
from epub_librarian.core.services import LibraryService
from epub_librarian.database.db import Database
from epub_librarian.epub.synthetic import make_epub
from epub_librarian.filesystem.safe_ops import safe_move
from epub_librarian.formats import extensions_for, read_cover, read_metadata, samples, text_chunks
from epub_librarian.pdf.synthetic import make_pdf


def test_pdf_metadata_and_text(tmp_path):
    p = make_pdf(tmp_path / "a.pdf", title="Sapiens : Une brève histoire", author="Yuval Noah Harari",
                 keywords="Histoire; Anthropologie", isbn="9782226257017", page_count=20)  # fmt: skip
    m = read_metadata(str(p))
    assert m.format == "pdf" and m.page_count == 20 and m.has_text
    assert m.title == "Sapiens : Une brève histoire" and m.authors == ["Yuval Noah Harari"]
    assert m.subjects == ["Histoire", "Anthropologie"]
    assert m.isbn == "9782226257017" and m.language == "fr" and m.date == "2019"


def test_pdf_samples_and_chunks(tmp_path):
    p = make_pdf(tmp_path / "a.pdf", page_count=40)
    s = samples(str(p), 3000)
    assert s.beginning and len(s.passages) == 3 and s.chapter_starts
    assert s.total_chars() <= 3300
    chunks = text_chunks(str(p), 2000, 5)
    assert len(chunks) == 5 and all(len(c) <= 2000 for c in chunks)


def test_scanned_pdf(tmp_path):
    m = read_metadata(str(make_pdf(tmp_path / "scan.pdf", title=None, author=None, scanned=True)))
    assert m.has_text is False and any("scanné" in w for w in m.warnings)
    assert samples(str(tmp_path / "scan.pdf")).beginning == ""


def test_corrupted_pdf(tmp_path):
    p = make_pdf(tmp_path / "bad.pdf", corrupt=True)
    with pytest.raises(EpubError):
        read_metadata(str(p))
    assert read_cover(str(p)) is None and samples(str(p)).beginning == "" and text_chunks(str(p)) == []


def test_encrypted_pdfs(tmp_path):
    from pypdf import PdfWriter

    src = make_pdf(tmp_path / "plain.pdf", title="Secret", author="Jean Dupont")
    w = PdfWriter(clone_from=str(src))
    w.encrypt(user_password="motdepasse", owner_password="owner", algorithm="RC4-128")
    with open(tmp_path / "locked.pdf", "wb") as fh:
        w.write(fh)
    with pytest.raises(EpubError, match="mot de passe"):
        read_metadata(str(tmp_path / "locked.pdf"))
    w = PdfWriter(clone_from=str(src))
    w.encrypt(user_password="", owner_password="owner", algorithm="RC4-128")  # opens without password
    with open(tmp_path / "owner_only.pdf", "wb") as fh:
        w.write(fh)
    assert read_metadata(str(tmp_path / "owner_only.pdf")).title == "Secret"


def test_word_junk_metadata_is_not_trusted(tmp_path):
    cfg = AppConfig()
    cfg.llm.provider = "none"
    make_pdf(
        tmp_path / "src" / "doc_final.pdf", title="Microsoft Word - doc_final.doc", author="Administrator"
    )
    svc = LibraryService(cfg, Database(tmp_path / "x.sqlite3"), None)
    res = svc.analyze(str(tmp_path / "src"))
    c = next(iter(res.classifications.values()))
    assert c.title is None or "Microsoft" not in c.title
    assert c.authors == []


def test_find_books_formats(tmp_path):
    make_epub(tmp_path / "a.epub")
    make_pdf(tmp_path / "b.PDF")
    (tmp_path / "c.txt").write_text("x")
    assert len(find_books(str(tmp_path))) == 2
    assert [os.path.basename(p) for p in find_books(str(tmp_path), extensions=extensions_for(["pdf"]))] == [
        "b.PDF"
    ]
    assert extensions_for(["epub"]) == (".epub",) and extensions_for([]) == (".epub", ".pdf")


def test_formats_setting(tmp_path):
    make_epub(tmp_path / "src" / "a.epub", title="Dune", authors=["Frank Herbert"])
    make_pdf(tmp_path / "src" / "b.pdf", title="Dune", author="Frank Herbert")
    cfg = AppConfig.from_dict({"library": {"formats": "epub"}, "llm": {"provider": "none"}})
    assert cfg.library.formats == ["epub"]
    res = LibraryService(cfg, Database(tmp_path / "x.sqlite3"), None).analyze(str(tmp_path / "src"))
    assert [b.filename for b in res.books] == ["a.epub"]


def test_pdf_keeps_its_extension_and_cross_format_duplicates(tmp_path, smart_llm):
    cfg = AppConfig()
    make_epub(
        tmp_path / "src" / "dune.epub", title="Dune", authors=["Frank Herbert"], subjects=["Science Fiction"]
    )
    make_pdf(tmp_path / "src" / "dune.pdf", title="Dune", author="Frank Herbert", keywords="Science-fiction")
    svc = LibraryService(cfg, Database(tmp_path / "x.sqlite3"), smart_llm)
    plan = svc.preview(str(tmp_path / "src"), str(tmp_path / "lib"))
    dests = sorted(os.path.basename(p.destination_path) for p in plan.proposals)
    assert dests == ["Herbert, Frank - Dune - 01 - Dune.epub", "Herbert, Frank - Dune - 01 - Dune.pdf"]
    assert len(plan.duplicates) == 1 and plan.duplicates[0].kind == "format"
    assert all(p.action.value == "move" for p in plan.proposals)  # both kept by default
    for p in plan.proposals:
        p.selected = True
    assert svc.apply_plan(plan).done == 2
    assert svc.undo().restored == 2


def test_safe_move_extension_rules(tmp_path):
    p = make_pdf(tmp_path / "a.pdf")
    with pytest.raises(FileOperationError):
        safe_move(str(p), str(tmp_path / "lib" / "a.epub"))  # format change refused
    out = safe_move(str(p), str(tmp_path / "lib" / "a.pdf"))
    assert os.path.exists(out.dst)
    (tmp_path / "x.docx").write_text("x")
    with pytest.raises(FileOperationError):
        safe_move(str(tmp_path / "x.docx"), str(tmp_path / "lib" / "x.docx"))


def test_pdf_without_llm_is_more_cautious(tmp_path):
    """The same metadata are trusted less in a PDF than in an EPUB."""
    cfg = AppConfig()
    cfg.llm.provider = "none"
    make_epub(
        tmp_path / "src" / "dune.epub", title="Dune", authors=["Frank Herbert"], subjects=["Science Fiction"]
    )
    make_pdf(tmp_path / "src" / "dune.pdf", title="Dune", author="Frank Herbert", keywords="Science Fiction")
    res = LibraryService(cfg, Database(tmp_path / "x.sqlite3"), None).analyze(str(tmp_path / "src"))
    conf = {b.format: res.classifications[b.sha256].confidence for b in res.books}
    assert conf["pdf"] < conf["epub"]
