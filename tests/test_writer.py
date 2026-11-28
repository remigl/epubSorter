"""Metadata written into the files: correct, verified, atomic, reversible."""

import os
import zipfile

import pytest

from epub_librarian.config.settings import AppConfig
from epub_librarian.core.errors import FileOperationError
from epub_librarian.core.services import LibraryService
from epub_librarian.database.db import Database
from epub_librarian.epub.synthetic import make_epub
from epub_librarian.filesystem.hashing import sha256_file
from epub_librarian.formats import read_metadata
from epub_librarian.pdf.synthetic import make_pdf
from epub_librarian.writer import MetadataUpdate, MetadataWriteSkipped, diff, restore_metadata, write_metadata

UPD = MetadataUpdate(
    title="Crime et Châtiment", authors=["Dostoïevski, Fiodor"], language="fr", series="Romans russes",
    series_index=2, subjects=["Littérature générale"], isbn="9782070360536",
)  # fmt: skip


def _crcs(path, skip_opf=True):
    with zipfile.ZipFile(path) as z:
        return {i.filename: i.CRC for i in z.infolist() if not (skip_opf and i.filename.endswith(".opf"))}


@pytest.mark.parametrize("epub3", [True, False])
def test_epub_write_and_restore(tmp_path, epub3):
    p = str(make_epub(tmp_path / "a.epub", epub3=epub3, title="IMG_3847", authors=["Dostoevsky, Fyodor"]))
    before_crcs, before_opf = _crcs(p), zipfile.ZipFile(p).read("OEBPS/content.opf")
    res = write_metadata(p, read_metadata(p), UPD)
    assert set(res.changed) == {"titre", "auteur", "série", "genre", "ISBN"}
    m = read_metadata(p)
    assert m.title == "Crime et Châtiment" and m.authors == ["Fiodor Dostoïevski"]
    assert m.series == "Romans russes" and m.series_index == 2.0 and m.isbn == "9782070360536"
    assert "Littérature générale" in m.subjects and m.language == "fr"
    assert _crcs(p) == before_crcs  # the book itself is untouched
    with zipfile.ZipFile(p) as z:
        assert z.namelist()[0] == "mimetype" and z.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
        opf = z.read("OEBPS/content.opf").decode()
    assert "Dostoïevski, Fiodor" in opf  # file-as kept for e-reader sorting
    if epub3:
        assert (
            "belongs-to-collection" in opf and "2026-01-01T00:00:00Z" not in opf
        )  # dcterms:modified updated
    else:
        assert 'opf:file-as="Dostoïevski, Fiodor"' in opf
    assert write_metadata(p, m, UPD) is None  # already correct: not rewritten
    restore_metadata(
        p, res.format, res.backup, res.backup_name, res.original_size, res.original_sha, res.new_sha
    )
    assert zipfile.ZipFile(p).read("OEBPS/content.opf") == before_opf and _crcs(p) == before_crcs
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".part")]


def test_pdf_write_and_byte_exact_restore(tmp_path):
    p = str(
        make_pdf(
            tmp_path / "a.pdf", title="Microsoft Word - doc1.doc", author="Administrator", keywords="Roman"
        )
    )
    original = open(p, "rb").read()
    res = write_metadata(p, read_metadata(p), MetadataUpdate(title="Le Comte de Monte-Cristo",
                                                              authors=["Dumas, Alexandre"], subjects=["Aventure"]))  # fmt: skip
    assert open(p, "rb").read().startswith(original)  # incremental: original bytes untouched
    m = read_metadata(p)
    assert (
        m.title == "Le Comte de Monte-Cristo"
        and m.authors == ["Alexandre Dumas"]
        and "Aventure" in m.subjects
    )
    restore_metadata(p, "pdf", b"", "", res.original_size, res.original_sha, res.new_sha)
    assert open(p, "rb").read() == original


def test_restore_refuses_a_file_modified_since(tmp_path):
    p = str(make_pdf(tmp_path / "a.pdf", title="x", author="y"))
    res = write_metadata(p, read_metadata(p), MetadataUpdate(title="Titre", authors=["Nom, Prénom"]))
    with open(p, "ab") as fh:
        fh.write(b"% user change")
    with pytest.raises(FileOperationError):
        restore_metadata(p, "pdf", b"", "", res.original_size, res.original_sha, res.new_sha)


def test_failed_swap_leaves_original(tmp_path, monkeypatch):
    p = str(make_epub(tmp_path / "a.epub", title="IMG_1", authors=[]))
    sha = sha256_file(p)
    import epub_librarian.writer.common as common

    def boom(*a, **k):
        raise OSError("disque plein")

    monkeypatch.setattr(common.os, "replace", boom)
    with pytest.raises(OSError):
        write_metadata(p, read_metadata(p), UPD)
    assert sha256_file(p) == sha and not [f for f in os.listdir(tmp_path) if f.endswith(".part")]


def test_drm_and_encrypted_files_are_skipped(tmp_path):
    p = make_epub(tmp_path / "drm.epub", title="IMG_1")
    with zipfile.ZipFile(p, "a") as z:
        z.writestr("META-INF/rights.xml", "<rights/>")
    with pytest.raises(MetadataWriteSkipped):
        write_metadata(str(p), read_metadata(str(p)), UPD)

    from pypdf import PdfWriter

    src = make_pdf(tmp_path / "plain.pdf", title="x", author="y")
    w = PdfWriter(clone_from=str(src))
    w.encrypt(user_password="", owner_password="owner", algorithm="RC4-128")
    with open(tmp_path / "enc.pdf", "wb") as fh:
        w.write(fh)
    with pytest.raises(MetadataWriteSkipped):
        write_metadata(str(tmp_path / "enc.pdf"), read_metadata(str(tmp_path / "enc.pdf")), UPD)


def test_diff():
    from epub_librarian.core.models import EpubMetadata

    good = EpubMetadata(title="Dune", authors=["Frank Herbert"], language="en", subjects=["Science-Fiction"])
    assert (
        diff(good, MetadataUpdate(title="Dune", authors=["Herbert, Frank"], subjects=["Science-Fiction"]))
        == []
    )
    comma = EpubMetadata(title="Dune", authors=["Herbert, Frank"], subjects=["Science-Fiction"])
    assert diff(comma, MetadataUpdate(title="Dune", authors=["Herbert, Frank"])) == ["auteur"]


def test_only_organised_books_get_new_metadata(tmp_path, smart_llm):
    src = tmp_path / "src"
    make_epub(src / "Dune 01.epub", title="Dune", authors=["Herbert, Frank"])  # metadata written
    make_epub(src / "IMG_1.epub", title=None, authors=[])  # unknown -> A Trier, untouched
    svc = LibraryService(AppConfig(), Database(tmp_path / "x.sqlite3"), smart_llm)
    plan = svc.preview(str(src), str(tmp_path / "lib"))
    dune = next(p for p in plan.proposals if p.source_path.endswith("Dune 01.epub"))
    assert any("Métadonnées corrigées" in n for n in dune.notes)
    for p in plan.proposals:
        p.selected = p.will_change
    unknown_before = sha256_file(src / "IMG_1.epub")
    res = svc.apply_plan(plan)
    assert res.metadata_written == 1
    lib_dune = next((tmp_path / "lib").rglob("Dune.epub"))
    assert read_metadata(str(lib_dune)).authors == ["Frank Herbert"]
    assert sha256_file(next((tmp_path / "lib").rglob("IMG_1.epub"))) == unknown_before
    # the rewritten file keeps its analysis: no new LLM call on the next run
    calls = len(smart_llm.calls)
    svc.analyze(str(tmp_path / "lib"))
    assert len(smart_llm.calls) == calls


def test_metadata_writing_can_be_disabled(tmp_path, smart_llm):
    make_epub(tmp_path / "src" / "d.epub", title="Dune", authors=["Herbert, Frank"])
    cfg = AppConfig()
    cfg.metadata.write_on_apply = False
    svc = LibraryService(cfg, Database(tmp_path / "x.sqlite3"), smart_llm)
    before = sha256_file(tmp_path / "src" / "d.epub")
    plan = svc.preview(str(tmp_path / "src"), str(tmp_path / "lib"))
    for p in plan.proposals:
        p.selected = True
    assert svc.apply_plan(plan).metadata_written == 0
    assert sha256_file(next((tmp_path / "lib").rglob("*.epub"))) == before


def test_config_v2_names_become_title_only():
    cfg = AppConfig.from_dict({"config_version": 2, "naming": {"template": "{author} - {title}",
                               "series_template": "{author} - {series} - {series_number} - {title}"}})  # fmt: skip
    assert cfg.naming.template == "{title}" and cfg.naming.series_template == "{title}"
    custom = AppConfig.from_dict({"config_version": 2, "naming": {"template": "{series_number} {title}"}})
    assert custom.naming.template == "{series_number} {title}"
