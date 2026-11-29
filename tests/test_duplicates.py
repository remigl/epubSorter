import shutil

from epub_librarian.config.settings import DuplicateSettings
from epub_librarian.core.models import BookFile, Classification, EpubMetadata
from epub_librarian.duplicates.detector import detect_duplicates, quality_score


def _b(path, sha, **meta):
    return BookFile(path=path, sha256=sha, size=1000, mtime_ns=0, metadata=EpubMetadata(**meta))


def _c(title, authors, **kw):
    return Classification(title=title, authors=authors, **kw)


def test_exact_duplicates_by_hash():
    books = [_b("/a/x.epub", "h1"), _b("/a/y.epub", "h1"), _b("/a/z.epub", "h2")]
    groups = detect_duplicates(books, {"h1": _c("A", ["X, Y"]), "h2": _c("B", ["X, Y"])})
    assert len(groups) == 1 and groups[0].kind == "exact" and groups[0].confidence == 1.0
    assert set(groups[0].paths) == {"/a/x.epub", "/a/y.epub"}


def test_same_book_different_files():
    books = [
        _b("/a/Foundation.epub", "h1"),
        _b("/a/Foundation - Isaac Asimov.epub", "h2"),
        _b("/a/Asimov - Foundation.epub", "h3"),
    ]
    cls = {
        "h1": _c("Foundation", ["Asimov, Isaac"], language="en"),
        "h2": _c("Foundation", ["Asimov, I."], language="en"),
        "h3": _c("FOUNDATION", ["Asimov, Isaac"], language="en"),
    }
    groups = detect_duplicates(books, cls)
    assert len(groups) == 1 and len(groups[0].paths) == 3 and groups[0].kind == "title"
    assert groups[0].confidence >= 0.9


def test_translation_is_probable_semantic_duplicate():
    books = [_b("/a/Foundation.epub", "h1"), _b("/a/Fondation (édition française).epub", "h2")]
    cls = {
        "h1": _c("Foundation", ["Asimov, Isaac"], language="en"),
        "h2": _c("Fondation", ["Asimov, Isaac"], language="fr", original_title="Foundation"),
    }
    g = detect_duplicates(books, cls)
    assert len(g) == 1 and g[0].kind == "semantic" and g[0].confidence < 0.9


def test_isbn_match():
    books = [_b("/a/1.epub", "h1"), _b("/a/2.epub", "h2")]
    cls = {"h1": _c("Fondation", ["Asimov, Isaac"], isbn="9782070360536"),
           "h2": _c("Fondation (poche)", ["Asimov, I."], isbn="9782070360536")}  # fmt: skip
    g = detect_duplicates(books, cls)
    assert g[0].kind == "isbn" and g[0].confidence == 0.97


def test_same_isbn_but_different_books_is_not_a_duplicate():
    """ISBNs in ebook metadata are often copied from another book."""
    books = [_b("/a/1.epub", "h1"), _b("/a/2.epub", "h2")]
    cls = {
        "h1": _c("Titre A", ["X, Y"], isbn="9782070360536"),
        "h2": _c("Autre chose", ["Z, W"], isbn="9782070360536"),
    }
    assert detect_duplicates(books, cls) == []


def test_series_volumes_are_not_duplicates():
    books = [
        _b("/a/dune1.epub", "h1"),
        _b("/a/dune2.epub", "h2"),
        _b("/a/t1.epub", "h3"),
        _b("/a/t2.epub", "h4"),
    ]
    cls = {
        "h1": _c("Dune", ["Herbert, Frank"], series="Dune", series_number=1),
        "h2": _c("Dune", ["Herbert, Frank"], series="Dune", series_number=2),
        "h3": _c("Les Rougon-Macquart tome 1", ["Zola, Émile"]),
        "h4": _c("Les Rougon-Macquart tome 2", ["Zola, Émile"]),
    }
    assert detect_duplicates(books, cls) == []


def test_different_authors_not_duplicates():
    books = [_b("/a/1.epub", "h1"), _b("/a/2.epub", "h2")]
    cls = {"h1": _c("Le Château", ["Kafka, Franz"]), "h2": _c("Le Château", ["Pagnol, Marcel"])}
    assert detect_duplicates(books, cls) == []


def test_probable_detection_can_be_disabled():
    books = [_b("/a/1.epub", "h1"), _b("/a/2.epub", "h2")]
    cls = {"h1": _c("Dune", ["Herbert, Frank"]), "h2": _c("Dune", ["Herbert, Frank"])}
    assert detect_duplicates(books, cls, DuplicateSettings(detect_probable=False)) == []


def test_best_copy_prefers_richer_file(tmp_path):
    rich = _b(
        "/a/rich.epub",
        "h1",
        epub_version="3.0",
        cover_href="c.png",
        isbn="9782070360536",
        description="d",
        authors=["A"],
    )
    poor = _b("/a/poor.epub", "h2", epub_version="2.0")
    assert quality_score(rich) > quality_score(poor)
    cls = {"h1": _c("Dune", ["Herbert, Frank"]), "h2": _c("Dune", ["Herbert, Frank"])}
    assert detect_duplicates([poor, rich], cls)[0].best_path == "/a/rich.epub"


def test_real_files_exact(epub_factory):
    p = epub_factory("a.epub")
    shutil.copy(p, p.parent / "b.epub")
    from epub_librarian.filesystem.hashing import sha256_file

    assert sha256_file(p) == sha256_file(p.parent / "b.epub")
