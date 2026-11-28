"""The committed synthetic EPUBs (tests/fixtures/epub) behave as documented."""

import pytest
from conftest import FIXTURES

from epub_librarian.config.settings import AppConfig
from epub_librarian.core.errors import EpubError
from epub_librarian.core.services import LibraryService
from epub_librarian.database.db import Database
from epub_librarian.epub import read_epub_metadata

EPUBS = FIXTURES / "epub"


def test_fixture_set_present():
    assert len(list(EPUBS.glob("*.epub"))) == 14


@pytest.mark.parametrize("name", ["corrupted_zip.epub", "truncated.epub"])
def test_corrupted(name):
    with pytest.raises(EpubError):
        read_epub_metadata(str(EPUBS / name))


def test_special_chars_are_sanitized(tmp_path):
    cfg = AppConfig()
    cfg.llm.provider = "none"
    svc = LibraryService(cfg, Database(tmp_path / "f.sqlite3"), None)
    plan = svc.preview(str(EPUBS), str(tmp_path / "lib"))
    names = {p.source_path.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]: p for p in plan.proposals}
    special = names["special_chars.epub"]
    assert not any(c in special.filename for c in '<>:"/\\|?*')
    assert len(names["long_title.epub"].filename) <= cfg.naming.max_filename_length
    assert names["corrupted_zip.epub"].error and names["truncated.epub"].error
    assert names["valid_epub3_copy.epub"].duplicate_group is not None
    assert plan.stats()["errors"] == 2


def test_pdf_fixtures(tmp_path):
    pdfs = FIXTURES / "pdf"
    assert len(list(pdfs.glob("*.pdf"))) == 5
    with pytest.raises(EpubError):
        read_epub_metadata  # noqa: B018 (imported for the EPUB tests)
        from epub_librarian.formats import read_metadata

        read_metadata(str(pdfs / "corrupted.pdf"))
    from epub_librarian.formats import read_metadata

    assert read_metadata(str(pdfs / "scanned.pdf")).has_text is False
    assert read_metadata(str(pdfs / "valid.pdf")).authors == ["Alexandre Dumas"]
