import json

from conftest import smart_responder

from epub_librarian.classifier.engine import ClassificationEngine
from epub_librarian.classifier.fusion import Candidate, combine_final, fuse, same_title
from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.config.settings import AppConfig
from epub_librarian.core.models import BookFile
from epub_librarian.epub.reader import read_epub_metadata
from epub_librarian.filesystem.hashing import sha256_file
from epub_librarian.llm.mock import MockProvider, UnavailableProvider


def _book(path) -> BookFile:
    import os

    st = os.stat(path)
    try:
        meta, err = read_epub_metadata(str(path)), None
    except Exception as e:  # noqa: BLE001
        meta, err = None, str(e)
    return BookFile(str(path), sha256_file(path), st.st_size, st.st_mtime_ns, meta, err)


def _engine(provider=None, db=None, cfg=None):
    cfg = cfg or AppConfig()
    return ClassificationEngine(cfg, Taxonomy(), db, provider)


# ---------------------------------------------------------------- fusion
def test_fusion_agreement_reinforces():
    d = fuse([Candidate("Dune", 0.8, "epub"), Candidate("DUNE", 0.8, "llm1")], same_title)
    assert d.value == "Dune" and d.confidence > 0.95 and d.agreeing == ["epub", "llm1"]


def test_fusion_conflict_lowers():
    d = fuse([Candidate("fantasy", 0.8, "subjects"), Candidate("scifi", 0.7, "llm1")])
    assert d.value == "fantasy" and d.confidence < 0.5


def test_weak_filename_conflict_barely_matters():
    d = fuse(
        [Candidate("La Communauté de l'Anneau", 0.85, "epub"), Candidate("LOTR", 0.2, "filename")], same_title
    )
    assert d.confidence > 0.8


def test_combine_final_dominated_by_weakest():
    assert combine_final({"a": 1.0, "b": 0.2}, {"a": 1, "b": 1}) < 0.5


# ---------------------------------------------------------------- taxonomy
def test_taxonomy_aliases_never_create_new_folders():
    t = Taxonomy()
    assert t.resolve_genre("Cyberpunk") == ("fiction", "scifi")
    assert t.resolve_genre("Dystopie") == ("fiction", "scifi")
    assert t.resolve_genre("FICTION / Fantasy / Epic") == ("fiction", "fantasy")
    assert t.resolve_genre("Roman policier historique") == ("fiction", "crime")
    assert t.genre_label("fiction", "scifi") == "Science-Fiction"
    assert t.genre_folder("fiction", "scifi") == "Imaginaire"
    assert t.resolve_type("BD") == "comics"


def test_taxonomy_override():
    t = Taxonomy.from_config({"genres": {"fiction": {"fantasy": {"folder": "Fantastique"}}}}, "detailed")
    assert t.genre_folder("fiction", "fantasy") == "Fantastique"
    assert t.fingerprint() != Taxonomy().fingerprint()
    # Grouped folder of the simple mode: placement only, the analyses stay valid.
    s = Taxonomy.from_config({"genres": {"fiction": {"fantasy": {"shelf": "Fantasy & Merveilleux"}}}})
    assert s.genre_folder("fiction", "fantasy") == "Fantasy & Merveilleux"
    assert s.genre_label("fiction", "fantasy") == "Fantasy"
    assert s.fingerprint() == Taxonomy().fingerprint()


def test_simple_mode_has_few_folders_and_keeps_the_analyses():
    simple, detailed = Taxonomy(), Taxonomy(mode="detailed")
    assert len(simple.folder_names()) <= 16 < len(detailed.folder_names())
    assert simple.fingerprint() == detailed.fingerprint() == "b12d2296e79f"  # no re-analysis needed
    assert {simple.shelf("fiction", g) for g in ("fantasy", "scifi", "horror")} == {"Imaginaire"}
    assert simple.shelf("fiction", "crime") == simple.shelf("fiction", "thriller") == "Policier & Thriller"
    assert simple.shelf("comics", None) == simple.shelf("manga", None) == "BD & Manga"
    assert simple.shelf("nonfiction", None) == "Essais & Divers"
    assert detailed.shelf("fiction", "fantasy") == "Fantasy"


# ---------------------------------------------------------------- engine
def test_heuristics_only_without_llm(epub_factory):
    b = _book(
        epub_factory(
            "x.epub", title="Dune", authors=["Frank Herbert"], subjects=["Science Fiction"], language="en"
        )
    )
    c = _engine().classify(b)
    assert c.title == "Dune" and c.authors == ["Herbert, Frank"]
    assert c.book_type == "fiction" and c.genre == "scifi"
    assert not c.llm_used and c.analysis_level == 0
    assert 0.7 <= c.confidence < 0.9  # good metadata but no semantic confirmation -> review


def test_llm_confirms_and_reaches_high_confidence(epub_factory, smart_llm):
    b = _book(epub_factory("Dune 01.epub", title="Dune", authors=["Frank Herbert"]))
    c = _engine(smart_llm).classify(b)
    assert c.llm_used and c.analysis_level == 1
    assert c.genre == "scifi" and "Space Opera" in c.subgenres
    assert c.series == "Dune" and c.series_number == 1
    assert c.confidence >= 0.9


def test_badly_named_book_goes_to_level2(epub_factory, smart_llm):
    b = _book(
        epub_factory("IMG_3847.epub", title="IMG_3847", authors=[], body_text="Le Messie de Dune. " * 300)
    )
    c = _engine(smart_llm).classify(b)
    assert c.analysis_level >= 2
    assert "Analysis level 2" in smart_llm.calls[0]  # metadata insufficient: straight to samples
    assert c.title == "Le Messie de Dune" and c.authors == ["Herbert, Frank"]


def test_metadata_sufficient_skips_llm(epub_factory):
    cfg = AppConfig()
    cfg.confidence.automatic = 0.7
    llm = MockProvider(smart_responder)
    b = _book(
        epub_factory(
            "x.epub", title="Dune", authors=["Frank Herbert"], subjects=["Science Fiction", "Space opera"]
        )
    )
    c = _engine(llm, cfg=cfg).classify(b)
    assert not c.llm_used and llm.calls == []


def test_invalid_json_retry_then_success(epub_factory):
    import itertools

    valid = json.dumps(smart_responder('Book file data:\n{\n "title": "Dune"\n}'))
    answers = itertools.chain(["not json at all"], itertools.repeat(valid))
    llm = MockProvider(lambda p: next(answers))
    eng = _engine(llm)
    c = eng.classify(_book(epub_factory("d.epub", title="Dune", authors=["Frank Herbert"])))
    assert len(llm.calls) >= 2 and "previous answer was invalid" in llm.calls[1]
    assert c.llm_used and eng.stats["invalid_json"] == 1


def test_invalid_json_everywhere_falls_back_to_metadata(epub_factory):
    llm = MockProvider(lambda p: "{{{ nope")
    cfg = AppConfig()
    cfg.analysis.level3_enabled = False
    eng = _engine(llm, cfg=cfg)
    c = eng.classify(_book(epub_factory("d.epub", title="Dune", authors=["Frank Herbert"], subjects=["SF"])))
    assert not c.llm_used and c.title == "Dune" and c.genre == "scifi"
    assert eng.stats["fallbacks"] >= 1


def test_llm_unavailable_circuit_breaker(epub_factory):
    llm = UnavailableProvider()
    eng = _engine(llm)
    for i in range(6):
        c = eng.classify(_book(epub_factory(f"b{i}.epub", title=f"Livre {i}", authors=["Jean Dupont"])))
        assert any("LLM indisponible" in w for w in c.warnings)
    assert llm.calls == 3  # disabled after 3 consecutive failures
    assert eng.llm_disabled_reason


def test_slow_model_timeout_falls_back(epub_factory):
    from epub_librarian.llm.base import LLMOptions

    llm = MockProvider(smart_responder, delay=5, options=LLMOptions(timeout=0.01))
    c = _engine(llm).classify(_book(epub_factory("d.epub", title="Dune", authors=["Frank Herbert"])))
    assert not c.llm_used and c.title == "Dune"


def test_cache_avoids_reanalysis(epub_factory, db, smart_llm):
    b = _book(epub_factory("d.epub", title="Dune", authors=["Frank Herbert"]))
    _engine(smart_llm, db).classify(b)
    n = len(smart_llm.calls)
    c2 = _engine(smart_llm, db).classify(b)
    assert len(smart_llm.calls) == n and c2.title == "Dune"
    # forcing re-runs the fusion but LLM answers come from the analysis cache
    _engine(smart_llm, db).classify(b, force=True)
    assert len(smart_llm.calls) == n


def test_corrupted_book_is_unknown(epub_factory, smart_llm):
    c = _engine(smart_llm).classify(_book(epub_factory("z.epub", corrupt="zip")))
    assert c.confidence == 0 and smart_llm.calls == []


def test_genre_type_mismatch_is_dropped(epub_factory):
    def bad(prompt):
        return {"title": "Histoire de France", "authors": ["Jules Michelet"], "type": "nonfiction", "genre": "fantasy",
                "confidence": 0.9, "field_confidence": {}, "reason": "x"}  # fmt: skip

    c = _engine(MockProvider(bad)).classify(
        _book(epub_factory("h.epub", title="Histoire de France", authors=["Jules Michelet"]))
    )
    assert c.book_type == "nonfiction" and c.genre is None
    assert any("incompatible" in w for w in c.warnings)


def test_overrides(epub_factory, smart_llm):
    eng = _engine(smart_llm)
    c = eng.classify(_book(epub_factory("d.epub", title="Dune", authors=["Frank Herbert"])))
    new = eng.apply_overrides(c, {"genre": "fantasy", "series_number": "3", "authors": "F. Herbert"})
    assert new.genre == "fantasy" and new.book_type == "fiction" and new.series_number == 3.0
    assert new.authors == ["Herbert, F."] and new.user_edited and new.confidences["genre"] == 1.0
    assert c.genre == "scifi"  # original untouched


def test_level3_notes(epub_factory):
    seen = []

    def responder(prompt):
        seen.append(prompt[:40])
        if prompt.startswith("Excerpt"):
            return {"notes": "Vaisseaux spatiaux, empire galactique."}
        if "Notes taken while reading" in prompt:
            return {"title": "Les Étoiles", "authors": ["Jean Dupont"], "type": "fiction", "genre": "scifi",
                    "confidence": 0.85, "field_confidence": {}, "reason": "SF"}  # fmt: skip
        return {"title": None, "type": "unknown", "confidence": 0.1, "field_confidence": {}, "reason": "?"}

    b = _book(epub_factory("IMG_1.epub", title=None, authors=[], chapter_count=10))
    c = _engine(MockProvider(responder)).classify(b)
    assert c.analysis_level == 3 and c.genre == "scifi"
    assert any(s.startswith("Excerpt") for s in seen)


def test_same_book_in_another_file_reuses_the_analysis(tmp_path):
    """EPUB + PDF (or a second edition) of the same book: one LLM analysis, same result."""
    from conftest import smart_responder

    from epub_librarian.config.settings import AppConfig
    from epub_librarian.core.services import LibraryService, speed_summary
    from epub_librarian.database.db import Database
    from epub_librarian.epub.synthetic import make_epub
    from epub_librarian.pdf.synthetic import make_pdf

    make_epub(tmp_path / "src" / "a_dune.epub", title="Dune", authors=["Frank Herbert"])
    make_pdf(tmp_path / "src" / "b_dune.pdf", title="Dune", author="Frank Herbert")
    make_epub(
        tmp_path / "src" / "c_dune_copy2.epub", title="DUNE", authors=["Herbert, Frank"], identifier="urn:x"
    )
    llm = MockProvider(smart_responder)
    svc = LibraryService(AppConfig(), Database(tmp_path / "x.sqlite3"), llm)
    res = svc.analyze(str(tmp_path / "src"))
    cls = [res.classifications[b.sha256] for b in res.books]
    assert {c.genre for c in cls} == {"scifi"} and all(c.confidence >= 0.9 for c in cls)
    assert res.stats["sibling_reuse"] == 2 and res.stats["llm_books"] == 1
    assert "repris d'un autre fichier" in speed_summary(res.stats)
    # a second run: everything comes from the cache
    res2 = LibraryService(AppConfig(), svc.db, llm).analyze(str(tmp_path / "src"))
    assert res2.stats["cached"] == 3 and res2.stats["llm_calls"] == 0


def test_different_books_are_not_reused(tmp_path):
    from conftest import smart_responder

    from epub_librarian.config.settings import AppConfig
    from epub_librarian.core.services import LibraryService
    from epub_librarian.database.db import Database
    from epub_librarian.epub.synthetic import make_epub

    make_epub(tmp_path / "src" / "a.epub", title="Dune", authors=["Frank Herbert"])
    make_epub(
        tmp_path / "src" / "b.epub", title="Le Messie de Dune", authors=["Frank Herbert"], identifier="urn:y"
    )
    svc = LibraryService(AppConfig(), Database(tmp_path / "x.sqlite3"), MockProvider(smart_responder))
    res = svc.analyze(str(tmp_path / "src"))
    assert res.stats["sibling_reuse"] == 0 and res.stats["llm_books"] == 2


def test_compact_answer_schema():
    from epub_librarian.llm.schema import build_schema

    props = build_schema(Taxonomy())["properties"]
    assert "suggested_folder" not in props and "suggested_filename" not in props
    assert props["topics"]["maxItems"] == 3 and props["subgenres"]["maxItems"] == 3
