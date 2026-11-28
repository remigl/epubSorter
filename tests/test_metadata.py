import pytest

from epub_librarian.metadata.authors import (
    author_key,
    authors_match,
    canonical_author,
    display_name,
    is_junk_author,
    normalize_author_list,
)
from epub_librarian.metadata.filename_parser import parse_filename
from epub_librarian.metadata.isbn import find_isbn, normalize_isbn
from epub_librarian.metadata.language import detect_language, normalize_language
from epub_librarian.metadata.series import format_series_number, parse_series
from epub_librarian.metadata.titles import (
    clean_title,
    is_junk_title,
    split_subtitle,
    strip_author_from_title,
    title_key,
)


@pytest.mark.parametrize(
    "raw", ["J.R.R. Tolkien", "JRR Tolkien", "Tolkien, J. R. R.", "J. R. R. Tolkien", "J.R.R.Tolkien"]
)
def test_tolkien_variants(raw):
    assert canonical_author(raw) == "Tolkien, J.R.R."


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Isaac Asimov", "Asimov, Isaac"),
        ("ISAAC ASIMOV", "Asimov, Isaac"),
        ("IAN BANKS", "Banks, Ian"),
        ("victor hugo", "Hugo, Victor"),
        ("Ursula K. Le Guin", "Le Guin, Ursula K."),
        ("Jean de La Fontaine", "La Fontaine, Jean de"),
        ("Honoré de Balzac", "Balzac, Honoré de"),
        ("Antoine de Saint-Exupéry", "Saint-Exupéry, Antoine de"),
        ("Martin Luther King Jr.", "King, Martin Luther, Jr."),
        ("Molière", "Molière"),
        ("C.S. Lewis", "Lewis, C.S."),
        ("JK Rowling", "Rowling, J.K."),
        ("Asimov, Isaac", "Asimov, Isaac"),
        ("村上春樹", "村上春樹"),
    ],
)
def test_canonical_author(raw, expected):
    assert canonical_author(raw) == expected


@pytest.mark.parametrize("raw", ["Unknown", "", None, "calibre", "Auteur inconnu", "1234"])
def test_junk_authors(raw):
    assert is_junk_author(raw)
    assert canonical_author(raw) is None


def test_author_list_split_and_dedupe():
    assert normalize_author_list(["Terry Pratchett & Neil Gaiman", "Neil Gaiman"]) == [
        "Pratchett, Terry",
        "Gaiman, Neil",
    ]
    assert normalize_author_list(["Tolkien, J.R.R.", "J. R. R. Tolkien"]) == ["Tolkien, J.R.R."]
    assert normalize_author_list(["Smith et al."]) == ["Smith"]


def test_author_match_and_keys():
    assert authors_match("Asimov, Isaac", "I. Asimov")
    assert not authors_match("Asimov, Isaac", "Asimov, Janet")
    assert author_key("J.R.R. Tolkien") == author_key("tolkien, j r r")
    assert display_name("Tolkien, J.R.R.") == "J.R.R. Tolkien"


@pytest.mark.parametrize(
    "text,series,number",
    [
        ("Dune 01", "Dune", 1),
        ("Dune 1", "Dune", 1),
        ("Dune - Tome 1", "Dune", 1),
        ("Dune, Book One", "Dune", 1),
        ("Dune #1", "Dune", 1),
        ("Dune tome 01", "Dune", 1),
        ("Le Seigneur des Anneaux, tome 1 : La Communauté de l'Anneau", "Le Seigneur des Anneaux", 1),
        ("The Fellowship of the Ring (The Lord of the Rings #1)", "The Lord of the Rings", 1),
        ("[Fondation 02] Fondation et Empire", "Fondation", 2),
        ("Harry Potter T03 - Le Prisonnier d'Azkaban", "Harry Potter", 3),
        ("Foundation and Empire (Foundation, Book 2)", "Foundation", 2),
        ("Les Rois maudits, tome IV", "Les Rois maudits", 4),
        ("La Tour sombre, livre troisième", "La Tour sombre", 3),
    ],
)
def test_series_parsing(text, series, number):
    info = parse_series(text)
    assert info is not None, text
    assert info.name == series and info.number == number


@pytest.mark.parametrize(
    "text", ["1984", "Catch 22", "Les Misérables", "La Horde du Contrevent", "Vol. 3", "Fahrenheit 451"]
)
def test_not_series(text):
    assert parse_series(text) is None


def test_series_number_format():
    assert format_series_number(1) == "01"
    assert format_series_number(12, 3) == "012"
    assert format_series_number(1.5) == "01.5"
    assert format_series_number(None) == ""


def test_isbn():
    assert normalize_isbn("978-2-07-036053-6") == "9782070360536"
    assert normalize_isbn("2070360539") == "9782070360536"  # ISBN-10 -> 13
    assert normalize_isbn("9782070360537") is None  # bad checksum
    assert find_isbn("urn:isbn:978-2-07-036053-6") == "9782070360536"
    assert find_isbn("urn:uuid:12345678-1234-4abc-8def-123456789012", strict=True) is None


@pytest.mark.parametrize(
    "title",
    [
        "IMG_3847",
        "978123456789",
        "livre_final",
        "Unknown",
        "Microsoft Word - roman.doc",
        "",
        "  ",
        "untitled",
    ],
)
def test_junk_titles(title):
    assert is_junk_title(clean_title(title) or title)


def test_clean_title():
    assert clean_title("Foundation (French Edition)") == "Foundation"
    assert clean_title("Dune_Messiah") == "Dune Messiah"
    assert clean_title("Dune [epub]") == "Dune"
    assert title_key("The Hobbit") == title_key("hobbit")
    assert split_subtitle("Sapiens : Une brève histoire") == ("Sapiens", "Une brève histoire")
    assert strip_author_from_title("Foundation - Isaac Asimov", ["Asimov, Isaac"]) == "Foundation"


@pytest.mark.parametrize(
    "name,title,authors",
    [
        ("Foundation - Isaac Asimov.epub", "Foundation", ["Asimov, Isaac"]),
        ("Herbert, Frank - Dune.epub", "Dune", ["Herbert, Frank"]),
        ("Le Seigneur des Anneaux - J.R.R. Tolkien.epub", "Le Seigneur des Anneaux", ["Tolkien, J.R.R."]),
        ("Dune (Frank Herbert).epub", "Dune", ["Herbert, Frank"]),
        ("Tolkien - LOTR.epub", "LOTR", ["Tolkien"]),
    ],
)
def test_filename_parser(name, title, authors):
    g = parse_filename(name)
    assert g.title == title and g.authors == authors


def test_filename_parser_series_and_junk():
    g = parse_filename("Frank Herbert - Dune - Tome 2 - Le Messie de Dune.epub")
    assert g.series == "Dune" and g.series_number == 2 and g.title == "Le Messie de Dune"
    assert parse_filename("IMG_3847.epub").junk
    assert parse_filename("9782070360536.epub").isbn == "9782070360536"


def test_filename_known_surnames():
    assert parse_filename("Foundation - Asimov.epub", {"asimov"}).authors == ["Asimov"]


def test_language():
    assert normalize_language("fre") == "fr"
    assert normalize_language("en-US") == "en"
    assert normalize_language("Français") == "fr"
    fr = "Le chat est sur la table et il ne veut pas descendre pour manger avec nous dans la cuisine. " * 5
    en = "The cat is on the table and he does not want to come down to eat with us in the kitchen. " * 5
    assert detect_language(fr)[0] == "fr"
    assert detect_language(en)[0] == "en"
    assert detect_language("trop court") == (None, 0.0)
