import os

import pytest

from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.config.settings import AppConfig, NamingSettings
from epub_librarian.core.models import (
    BookFile,
    Classification,
    ConfidenceLevel,
    DuplicateGroup,
    EpubMetadata,
    ProposalAction,
)
from epub_librarian.organizer.naming import build_filename, render
from epub_librarian.organizer.planner import Planner
from epub_librarian.organizer.sanitize import RESERVED, sanitize_component, sanitize_filename


# ---------------------------------------------------------------- sanitize
@pytest.mark.parametrize("ch", list('<>:"/\\|?*'))
def test_forbidden_windows_chars(ch):
    out = sanitize_component(f"a{ch}b")
    assert not any(c in out for c in '<>:"/\\|?*')


@pytest.mark.parametrize("name", sorted(RESERVED))
def test_reserved_names(name):
    assert sanitize_component(name).upper() != name
    assert sanitize_component(name.lower() + ".txt").startswith("_")


def test_trailing_dots_spaces_control_chars():
    assert sanitize_component("Tolkien, J.R.R.") == "Tolkien, J.R.R"
    assert sanitize_component("  ...hidden. . ") == "hidden"
    assert sanitize_component("a\x00b\x1fc") == "abc"
    assert sanitize_component("") == "_"


def test_long_names():
    s = sanitize_component("mot " * 100, max_len=60)
    assert len(s) <= 60 and not s.endswith(" ")
    f = sanitize_filename("é" * 300, ".epub", 150)
    assert f.endswith(".epub") and len(f) <= 150 and len(f.encode()) <= 255


# ---------------------------------------------------------------- naming
def test_render_drops_empty_tokens():
    assert render("{author} - {series} - {series_number} - {title}", {"author": "A", "title": "T"}) == "A - T"


def test_default_names_title_only():
    n = NamingSettings()
    c = Classification(
        title="La Communauté de l'Anneau",
        authors=["Tolkien, J.R.R."],
        series="Le Seigneur des Anneaux",
        series_number=1,
    )
    assert build_filename(c, n, "?") == "La Communauté de l'Anneau.epub"
    assert build_filename(c, n, "?", ext=".pdf") == "La Communauté de l'Anneau.pdf"
    assert build_filename(Classification(title="Dune", authors=["Herbert, Frank"]), n, "?") == "Dune.epub"


def test_custom_templates_and_author_format():
    n = NamingSettings(template="{author} - {title}", series_template="{series_number} - {title}")
    assert (
        build_filename(Classification(title="Dune", authors=["Herbert, Frank"]), n, "?")
        == "Frank Herbert - Dune.epub"
    )
    c = Classification(title="Les Deux Tours", authors=["Tolkien, J.R.R."], series="LOTR", series_number=2)
    assert build_filename(c, n, "?") == "02 - Les Deux Tours.epub"
    many = Classification(title="Good Omens", authors=["Pratchett, Terry", "Gaiman, Neil", "X, Y"])
    assert build_filename(many, n, "?") == "Terry Pratchett et al. - Good Omens.epub"
    n.author_format = "last_first"
    assert (
        build_filename(Classification(title="Dune", authors=["Herbert, Frank"]), n, "?")
        == "Herbert, Frank - Dune.epub"
    )


def test_naming_is_deterministic():
    n = NamingSettings()
    c = Classification(title="Fondation", authors=["Asimov, Isaac"], series="Fondation", series_number=1)
    assert len({build_filename(c, n, "?") for _ in range(20)}) == 1


# ---------------------------------------------------------------- planner
def _book(tmp_path, name, sha):
    p = tmp_path / "src" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(sha.encode())
    return BookFile(str(p), sha, p.stat().st_size, p.stat().st_mtime_ns, EpubMetadata(title="x"))


def _cls(conf=0.95, **kw):
    base = dict(title="Dune", authors=["Herbert, Frank"], book_type="fiction", genre="scifi",
                confidences={"series": 0.95, "series_number": 0.95})  # fmt: skip
    base.update(kw)
    return Classification(confidence=conf, **base)


def _plan(tmp_path, books, cls, dups=None, cfg=None, mode="simple"):
    cfg = cfg or AppConfig()
    return Planner(cfg, Taxonomy(mode=mode)).build(
        books, cls, dups or [], str(tmp_path / "src"), str(tmp_path / "lib")
    )


def test_plan_levels_and_folders(tmp_path):
    books = [
        _book(tmp_path, "a.epub", "h1"),
        _book(tmp_path, "b.epub", "h2"),
        _book(tmp_path, "c.epub", "h3"),
    ]
    cls = {"h1": _cls(0.95), "h2": _cls(0.8, title="Le Messie de Dune"), "h3": _cls(0.4, title="??")}
    plan = _plan(tmp_path, books, cls)
    a, b, c = plan.proposals
    assert a.level == ConfidenceLevel.HIGH and a.selected
    assert a.folder_parts == ["Imaginaire", "Frank Herbert"]  # Genre / Auteur / fichier
    assert b.level == ConfidenceLevel.REVIEW and not b.selected
    assert c.level == ConfidenceLevel.LOW and c.action == ProposalAction.UNSORTED and not c.selected
    assert c.destination_path.endswith(os.path.join("A Trier", "c.epub"))
    assert plan.stats()["high"] == 1 and plan.stats()["selected"] == 1


def test_max_depth_and_series_folder(tmp_path):
    cfg = AppConfig()
    cfg.organization.max_depth = 4
    cfg.organization.group_by_type = cfg.organization.group_by_series = True
    books = [_book(tmp_path, "a.epub", "h1")]
    plan = _plan(tmp_path, books, {"h1": _cls(series="Dune", series_number=1)}, cfg=cfg)
    p = plan.proposals[0]
    assert p.folder_parts == ["Fiction", "Imaginaire", "Frank Herbert", "Dune"]
    assert p.filename == "Dune.epub"
    cfg.organization.max_depth = 2
    p = _plan(tmp_path, books, {"h1": _cls(series="Dune", series_number=1)}, cfg=cfg).proposals[0]
    assert p.folder_parts == ["Fiction", "Imaginaire"]


def test_uncertain_series_number_not_used(tmp_path):
    books = [_book(tmp_path, "a.epub", "h1")]
    c = _cls(series="Dune", series_number=1, confidences={"series": 0.95, "series_number": 0.5})
    p = _plan(tmp_path, books, {"h1": c}).proposals[0]
    assert p.filename == "Dune.epub"
    assert any("incertain" in n for n in p.notes)


def test_collisions_get_suffix_and_existing_files_are_never_targets(tmp_path):
    books = [_book(tmp_path, "a.epub", "h1"), _book(tmp_path, "b.epub", "h2")]
    existing = tmp_path / "lib" / "Imaginaire" / "Frank Herbert" / "Dune.epub"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"another book")
    plan = _plan(tmp_path, books, {"h1": _cls(), "h2": _cls()})
    dests = [p.destination_path for p in plan.proposals]
    assert len(set(dests)) == 2 and str(existing) not in dests
    assert dests[0].endswith("Dune (2).epub")


def test_identical_file_already_in_library(tmp_path):
    books = [_book(tmp_path, "a.epub", "h1")]
    existing = tmp_path / "lib" / "Imaginaire" / "Frank Herbert" / "Dune.epub"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(open(books[0].path, "rb").read())
    import hashlib

    books[0].sha256 = hashlib.sha256(existing.read_bytes()).hexdigest()
    p = _plan(tmp_path, books, {books[0].sha256: _cls()}).proposals[0]
    assert p.action == ProposalAction.DUPLICATE and "Doublons" in p.destination_path and not p.selected


def test_already_in_place(tmp_path):
    lib = tmp_path / "lib" / "Imaginaire" / "Frank Herbert"
    lib.mkdir(parents=True)
    f = lib / "Dune.epub"
    f.write_bytes(b"x")
    b = BookFile(str(f), "h1", 1, f.stat().st_mtime_ns, EpubMetadata())
    p = (
        Planner(AppConfig(), Taxonomy())
        .build([b], {"h1": _cls()}, [], str(tmp_path / "lib"), str(tmp_path / "lib"))
        .proposals[0]
    )
    assert p.action == ProposalAction.NONE and not p.selected


def test_duplicate_resolutions(tmp_path):
    books = [_book(tmp_path, "a.epub", "h1"), _book(tmp_path, "b.epub", "h1")]
    g = DuplicateGroup(1, "exact", 1.0, [books[0].path, books[1].path], books[0].path)
    a, b = _plan(tmp_path, books, {"h1": _cls()}, [g]).proposals
    assert a.action == ProposalAction.MOVE and b.action == ProposalAction.DUPLICATE and not b.selected
    g.resolution = "keep_best"
    a, b = _plan(tmp_path, books, {"h1": _cls()}, [g]).proposals
    assert b.action == ProposalAction.DUPLICATE and b.selected  # explicit user choice
    g.resolution = "keep_all"
    a, b = _plan(tmp_path, books, {"h1": _cls()}, [g]).proposals
    assert a.action == b.action == ProposalAction.MOVE and a.destination_path != b.destination_path
    g.resolution = "ignore"
    assert all(p.action == ProposalAction.SKIP for p in _plan(tmp_path, books, {"h1": _cls()}, [g]).proposals)


def test_adaptive_genre_folders(tmp_path):
    cfg = AppConfig()
    cfg.organization.min_books_per_genre = 2
    books = [_book(tmp_path, f"{i}.epub", f"h{i}") for i in range(3)]
    cls = {
        "h0": _cls(),
        "h1": _cls(title="Dune 2"),
        "h2": _cls(title="Le Hobbit", authors=["Tolkien, J.R.R."], genre="fantasy"),
    }
    parts = [p.folder_parts for p in _plan(tmp_path, books, cls, cfg=cfg, mode="detailed").proposals]
    assert parts[0][0] == "Science-Fiction"
    assert parts[2][0] == "Autres romans"  # a single fantasy book does not create a folder


def test_path_length_limit(tmp_path):
    cfg = AppConfig()
    cfg.naming.max_path_length = len(str(tmp_path / "lib")) + 80
    books = [_book(tmp_path, "a.epub", "h1")]
    p = _plan(tmp_path, books, {"h1": _cls(title="Un titre extrêmement long " * 10)}, cfg=cfg).proposals[0]
    assert len(p.destination_path) <= cfg.naming.max_path_length + 40  # filename shortened (min 40 chars)
    assert p.destination_path.endswith(".epub")


def test_error_books_are_skipped(tmp_path):
    b = BookFile(str(tmp_path / "bad.epub"), "hx", 1, 0, None, "corrompu")
    p = _plan(tmp_path, [b], {}).proposals[0]
    assert p.action == ProposalAction.SKIP and p.error and not p.selected


def test_types_without_genres_are_the_first_level(tmp_path):
    books = [_book(tmp_path, "a.epub", "h1")]
    p = _plan(
        tmp_path, books, {"h1": _cls(book_type="poetry", genre=None, authors=["Baudelaire, Charles"])}
    ).proposals[0]
    assert p.folder_parts == ["Poésie & Théâtre", "Charles Baudelaire"]


def test_old_config_files_switch_to_genre_author():
    old = AppConfig.from_dict(
        {"organization": {"max_depth": 3, "group_by_type": True, "group_by_series": True}}
    )
    assert (old.organization.group_by_type, old.organization.max_depth) == (False, 2)
    custom = AppConfig.from_dict({"organization": {"max_depth": 4, "group_by_type": True}})
    assert custom.organization.group_by_type and custom.organization.max_depth == 4  # user choice kept
    kept = AppConfig.from_dict({"config_version": 2, "organization": {"max_depth": 3, "group_by_type": True}})
    assert kept.organization.group_by_type


def test_same_titles_keep_their_volume_number(tmp_path):
    books = [_book(tmp_path, f"Akira Book 0{i}.pdf", f"h{i}") for i in (2, 3, 5)]
    cls = {
        f"h{i}": _cls(title="Akira", authors=["Otomo, Katsuhiro"], book_type="manga", genre=None)
        for i in (2, 3, 5)
    }
    names = sorted(os.path.basename(p.destination_path) for p in _plan(tmp_path, books, cls).proposals)
    assert names == ["Akira 02.pdf", "Akira 03.pdf", "Akira 05.pdf"]


def test_same_titles_without_numbers_get_a_suffix(tmp_path):
    books = [_book(tmp_path, "x.epub", "h1"), _book(tmp_path, "y.epub", "h2")]
    names = sorted(
        os.path.basename(p.destination_path)
        for p in _plan(tmp_path, books, {"h1": _cls(), "h2": _cls()}).proposals
    )
    assert names == ["Dune (2).epub", "Dune.epub"]


def test_user_confirmation_turns_a_low_decision_into_a_real_destination(tmp_path):
    from epub_librarian.classifier.engine import ClassificationEngine

    books = [_book(tmp_path, "Les Cosaques Tolstoi.pdf", "h1")]
    low = _cls(0.67, title="Les Cosaques", authors=["Tolstoï, Léon"], genre="historical",
               confidences={"title": 0.9, "authors": 0.55, "type": 0.9, "genre": 0.86})  # fmt: skip
    p = _plan(tmp_path, books, {"h1": low}).proposals[0]
    assert p.action == ProposalAction.UNSORTED
    eng = ClassificationEngine(AppConfig(), Taxonomy())
    confirmed = eng.apply_overrides(low, {"title": "Les Cosaques", "authors": ["Léon Tolstoï"], "book_type": "fiction",
                                          "genre": "historical", "series": None, "series_number": None})  # fmt: skip
    assert confirmed.confidence == 1.0
    p = _plan(tmp_path, books, {"h1": confirmed}).proposals[0]
    assert p.action == ProposalAction.MOVE and p.selected
    assert p.folder_parts == ["Littérature", "Léon Tolstoï"] and p.filename == "Les Cosaques.pdf"


def test_watchmen_volumes_stay_together_in_order(tmp_path):
    """Real case: 10 volumes, the LLM hesitated between comics and science fiction."""
    books, cls = [], {}
    genres = {1: ("comics", None, 0.75), 2: ("fiction", "scifi", 0.92), 3: ("fiction", "scifi", 0.92),
              4: ("fiction", "scifi", 0.92), 5: ("fiction", "scifi", 0.87), 6: ("comics", None, 0.91),
              7: ("comics", None, 0.75), 9: ("comics", None, 0.91), 10: ("fiction", "scifi", 0.82),
              11: ("comics", None, 0.75)}  # fmt: skip
    for n, (btype, genre, conf) in genres.items():
        b = _book(tmp_path, f"{n:02d} - Watchmen.epub", f"h{n}")
        books.append(b)
        cls[b.sha256] = _cls(conf, title="Watchmen", authors=["Moore, Alan", "Gibbons, Dave"], book_type=btype,
                             genre=genre, confidences={"title": 0.95, "authors": 0.95, "type": conf, "genre": conf})  # fmt: skip
    plan = _plan(tmp_path, books, cls)
    folders = {tuple(p.folder_parts) for p in plan.proposals}
    assert len(folders) == 1, folders  # one single folder
    names = [os.path.basename(p.destination_path) for p in plan.proposals]
    assert names == [f"Watchmen {n:02d}.epub" for n in genres]  # volume order kept
    p1 = plan.proposals[0]
    assert p1.classification.series == "Watchmen" and p1.classification.series_number == 1


def test_user_choice_wins_for_the_whole_series(tmp_path):
    books = [_book(tmp_path, f"{n:02d} - Watchmen.epub", f"h{n}") for n in (1, 2, 3)]
    cls = {b.sha256: _cls(0.92, title="Watchmen", authors=["Moore, Alan"]) for b in books}
    cls["h1"] = _cls(
        1.0, title="Watchmen", authors=["Moore, Alan"], book_type="comics", genre=None, user_edited=True
    )
    parts = {tuple(p.folder_parts) for p in _plan(tmp_path, books, cls).proposals}
    assert parts == {("BD & Manga", "Alan Moore")}


def test_different_works_of_an_author_are_not_merged(tmp_path):
    books = [_book(tmp_path, "a.epub", "h1"), _book(tmp_path, "b.epub", "h2")]
    cls = {"h1": _cls(title="Dune"), "h2": _cls(title="Les Enfants de Dune", genre="fantasy")}
    parts = [p.folder_parts[0] for p in _plan(tmp_path, books, cls, mode="detailed").proposals]
    assert parts == ["Science-Fiction", "Fantasy"]


def test_les_possedes_volumes_are_not_duplicates_and_stay_together(tmp_path):
    """Real case: "Les possédés I" (LLM: Fantasy, title without "I") and "Les possédés II"."""
    from epub_librarian.duplicates.detector import detect_duplicates

    a = _book(tmp_path, "Dostoïevski - Les possédés I.pdf", "h1")
    b = _book(tmp_path, "Dostoïevski - Les possédés II.pdf", "h2")
    c = _book(tmp_path, "Crime et Châtiment.epub", "h3")
    d = _book(tmp_path, "Les Frères Karamazov.epub", "h4")
    dosto = ["Dostoïevski, Fiodor"]
    cls = {
        "h1": _cls(0.96, title="Les possédés", authors=dosto, genre="fantasy", original_title="Бесы",
                   confidences={"title": 0.96, "authors": 0.96, "type": 0.96, "genre": 0.93}),
        "h2": _cls(0.93, title="Les possédés II", authors=dosto, genre="literary", original_title="Бесы",
                   confidences={"title": 0.93, "authors": 0.93, "type": 0.93, "genre": 0.93}),
        "h3": _cls(0.95, title="Crime et Châtiment", authors=dosto, genre="literary"),
        "h4": _cls(0.95, title="Les Frères Karamazov", authors=dosto, genre="literary"),
    }  # fmt: skip
    for x in (cls["h1"], cls["h2"], cls["h3"]):
        x.isbn = "9782070360536"  # one ISBN for the whole set (+ a wrong one copied on another book)
    books = [a, b, c, d]
    assert detect_duplicates(books, cls) == []  # different volumes, not duplicates
    plan = _plan(tmp_path, books, cls)
    p1, p2 = plan.proposals[:2]
    assert p1.action == p2.action == ProposalAction.MOVE
    assert p1.folder_parts == p2.folder_parts == ["Littérature", "Fiodor Dostoïevski"]  # the author decides
    assert (p1.filename, p2.filename) == ("Les possédés 01.pdf", "Les possédés 02.pdf")
    assert p2.classification.series == "Les possédés" and p2.classification.series_number == 2


def test_kings_are_not_volumes(tmp_path):
    books = [_book(tmp_path, "Richard II.epub", "h1"), _book(tmp_path, "Richard III.epub", "h2")]
    shak = ["Shakespeare, William"]
    cls = {"h1": _cls(title="Richard II", authors=shak, book_type="theatre", genre=None),
           "h2": _cls(title="Richard III", authors=shak, book_type="theatre", genre=None)}  # fmt: skip
    names = sorted(p.filename for p in _plan(tmp_path, books, cls).proposals)
    assert names == ["Richard II.epub", "Richard III.epub"]


def test_volumes_in_the_same_folder_keep_their_own_genre(tmp_path):
    """Simple mode: Fantasy and Science-Fiction volumes all go to "Imaginaire", nothing to align."""
    books = [_book(tmp_path, f"{n:02d} - Hyperion.epub", f"h{n}") for n in (1, 2)]
    cls = {"h1": _cls(0.9, title="Hyperion", authors=["Simmons, Dan"], genre="scifi"),
           "h2": _cls(0.9, title="Hyperion", authors=["Simmons, Dan"], genre="fantasy")}  # fmt: skip
    plan = _plan(tmp_path, books, cls)
    assert {tuple(p.folder_parts) for p in plan.proposals} == {("Imaginaire", "Dan Simmons")}
    assert [p.classification.genre for p in plan.proposals] == ["scifi", "fantasy"]
    assert not any("aligné" in w for p in plan.proposals for w in p.classification.warnings)


def _dosto(tmp_path, odd_conf, user_edited=False):
    titles = ["Crime et Châtiment", "Les Frères Karamazov", "L'Idiot", "Les Nuits blanches"]
    books = [_book(tmp_path, f"{t}.epub", f"h{i}") for i, t in enumerate(titles)]
    cls = {f"h{i}": _cls(0.95, title=t, authors=["Dostoïevski, Fiodor"], genre="literary")
           for i, t in enumerate(titles)}  # fmt: skip
    books.append(_book(tmp_path, "Le Joueur.epub", "hx"))
    cls["hx"] = _cls(0.85, title="Le Joueur", authors=["Dostoïevski, Fiodor"], genre="crime",
                     user_edited=user_edited,
                     confidences={"title": 0.95, "authors": 0.95, "type": 0.95, "genre": odd_conf})  # fmt: skip
    return {os.path.basename(p.source_path): p for p in _plan(tmp_path, books, cls).proposals}


def test_an_isolated_book_follows_its_author(tmp_path):
    p = _dosto(tmp_path, 0.8)["Le Joueur.epub"]
    assert p.folder_parts == ["Littérature", "Fiodor Dostoïevski"]
    assert any("autres livres de l'auteur" in w for w in p.classification.warnings)


def test_author_alignment_respects_certain_and_user_genres(tmp_path):
    assert _dosto(tmp_path, 0.99)["Le Joueur.epub"].folder_parts[0] == "Policier & Thriller"
    assert _dosto(tmp_path, 0.8, user_edited=True)["Le Joueur.epub"].folder_parts[0] == "Policier & Thriller"
    cfg = AppConfig()
    cfg.organization.author_genre_consistency = False
    books = [_book(tmp_path, "a.epub", "h1")]
    assert _plan(tmp_path, books, {"h1": _cls()}, cfg=cfg).proposals[0].folder_parts[0] == "Imaginaire"


def test_an_author_with_few_books_is_not_used(tmp_path):
    books = [_book(tmp_path, "a.epub", "h1"), _book(tmp_path, "b.epub", "h2")]
    cls = {"h1": _cls(title="Dune"), "h2": _cls(0.85, title="Autre", genre="crime",
                                                 confidences={"genre": 0.7})}  # fmt: skip
    parts = [p.folder_parts[0] for p in _plan(tmp_path, books, cls).proposals]
    assert parts == ["Imaginaire", "Policier & Thriller"]
