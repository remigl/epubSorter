import zipfile

import pytest

from epub_librarian.core.errors import EpubError
from epub_librarian.epub import (
    EpubReader,
    build_samples,
    full_text_chunks,
    read_epub_cover,
    read_epub_metadata,
)
from epub_librarian.epub.reader import html_to_text
from epub_librarian.epub.synthetic import make_epub


def test_epub3_metadata(epub_factory):
    p = epub_factory(
        "a.epub", title="Fondation", authors=["Isaac Asimov"], isbn="978-2-07-036053-6", series="Fondation",
        series_index=1, subjects=["Science-fiction"], description="<p>Un <b>empire</b> s'effondre.</p>",
        publisher="Gallimard", date="1966", chapter_count=8,
    )  # fmt: skip
    m = read_epub_metadata(str(p))
    assert m.title == "Fondation"
    assert m.authors == ["Isaac Asimov"]
    assert m.isbn == "9782070360536"
    assert m.series == "Fondation" and m.series_index == 1.0
    assert m.subjects == ["Science-fiction"]
    assert m.description == "Un empire s'effondre."
    assert m.publisher == "Gallimard" and m.date == "1966"
    assert m.language == "fr"
    assert m.epub_version == "3.0"
    assert m.has_cover
    assert m.toc[:2] == ["Chapitre 1", "Chapitre 2"]
    assert m.chapter_count == 8


def test_epub2_metadata_and_ncx(epub_factory):
    p = epub_factory("b.epub", epub3=False, title="Dune", authors=["Frank Herbert"], language="en")
    m = read_epub_metadata(str(p))
    assert m.epub_version == "2.0"
    assert m.title == "Dune" and m.authors == ["Frank Herbert"] and m.language == "en"
    assert m.toc[0] == "Chapter 1"
    assert m.cover_href and m.cover_href.endswith("cover.png")


def test_cover_bytes(epub_factory):
    p = epub_factory("c.epub")
    data = read_epub_cover(str(p))
    assert data and data.startswith(b"\x89PNG")


def test_no_metadata(epub_factory):
    m = read_epub_metadata(str(epub_factory("n.epub", no_metadata=True)))
    assert m.title is None and m.authors == [] and m.language is None


@pytest.mark.parametrize("kind", ["zip", "truncated"])
def test_corrupted_zip_raises(epub_factory, kind):
    p = epub_factory(f"{kind}.epub", corrupt=kind)
    with pytest.raises(EpubError):
        read_epub_metadata(str(p))
    assert read_epub_cover(str(p)) is None


def test_missing_container_falls_back_to_opf(epub_factory):
    m = read_epub_metadata(str(epub_factory("nc.epub", corrupt="no_container", title="Sans container")))
    assert m.title == "Sans container"


def test_broken_opf_is_recovered_or_reported(epub_factory):
    p = epub_factory("bo.epub", corrupt="bad_opf", title="X")
    try:
        m = read_epub_metadata(str(p))
    except EpubError:
        return
    assert m is not None


def test_xml_entities_are_not_resolved(epub_factory):
    m = read_epub_metadata(str(epub_factory("xxe.epub", corrupt="entities")))
    assert not any("root:" in s for s in m.subjects)  # /etc/passwd never read


def test_zip_member_size_limit(tmp_path, monkeypatch):
    p = make_epub(tmp_path / "big.epub")
    import epub_librarian.epub.reader as reader

    monkeypatch.setattr(reader, "MAX_XML_BYTES", 10)
    with pytest.raises(EpubError):
        read_epub_metadata(str(p))


def test_not_a_file(tmp_path):
    with pytest.raises(EpubError):
        read_epub_metadata(str(tmp_path / "missing.epub"))


def test_samples_level2(epub_factory):
    p = epub_factory("s.epub", chapter_count=12, isbn="9782070360536")
    s = build_samples(str(p), 3000)
    assert s.beginning and len(s.passages) >= 2 and s.chapter_starts
    assert s.isbn == "9782070360536"
    assert s.total_chars() <= 3000 + 200
    assert s.toc


def test_samples_on_broken_file(epub_factory):
    s = build_samples(str(epub_factory("z.epub", corrupt="zip")))
    assert s.beginning == "" and s.passages == []


def test_full_text_chunks_spread(epub_factory):
    p = epub_factory("f.epub", chapter_count=30, chapter_paragraphs=20)
    chunks = full_text_chunks(str(p), chunk_chars=2000, max_chunks=5)
    assert len(chunks) == 5 and all(len(c) <= 2000 for c in chunks)


def test_html_to_text_blocks():
    txt = html_to_text(
        b"<html><head><style>x{}</style></head><body><h1>T</h1><p>a b</p><script>evil()</script><p>c</p></body></html>"
    )
    assert txt.splitlines() == ["T", "a b", "c"]


def test_reader_spine_and_iter_texts(epub_factory):
    p = epub_factory("t.epub", chapter_count=3)
    with EpubReader(str(p)) as r:
        texts = [t for _, t in r.iter_texts()]
    assert len(texts) == 4  # title page + 3 chapters
    assert "Chapitre 2" in texts[2]


def test_epub_without_spine_uses_manifest(tmp_path):
    p = tmp_path / "nospine.epub"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr(
            "META-INF/container.xml",
            '<container><rootfiles><rootfile full-path="c.opf"/></rootfiles></container>',
        )
        z.writestr(
            "c.opf",
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:title>Minimal</dc:title></metadata><manifest>"
            '<item id="a" href="a.html" media-type="application/xhtml+xml"/></manifest><spine/></package>',
        )
        z.writestr("a.html", "<html><body><p>Bonjour</p></body></html>")
    with EpubReader(str(p)) as r:
        assert r.read_metadata().title == "Minimal"
        assert [t for _, t in r.iter_texts()] == ["Bonjour"]
