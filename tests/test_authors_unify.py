"""One author = one folder, whatever the spelling."""

from collections import Counter

import pytest

from epub_librarian.config.settings import AppConfig
from epub_librarian.core.services import LibraryService
from epub_librarian.database.db import Database
from epub_librarian.epub.synthetic import make_epub
from epub_librarian.metadata.author_resolver import resolve_authors, translit_key
from epub_librarian.metadata.authors import authors_match, canonical_author

DOSTO = ["Fiodor Dostoïevski", "Fédor Dostoievski", "Fyodor Dostoevsky", "F. Dostoyevsky", "Fjodor Dostojewski",
         "Dostoïevski", "Fiodor Mikhaïlovitch Dostoïevski"]  # fmt: skip


def _usage(names, extra=None):
    u = Counter(canonical_author(n) for n in names)
    for k, v in (extra or {}).items():
        u[canonical_author(k)] += v
    return u


def test_dostoievski_variants_are_one_author():
    mapping, groups = resolve_authors(_usage(DOSTO, {"Fiodor Dostoïevski": 3}))
    assert len(groups) == 1
    assert set(mapping.values()) == {"Dostoïevski, Fiodor"}  # the most used spelling


@pytest.mark.parametrize(
    "a,b",
    [("Léon Tolstoï", "Leo Tolstoy"), ("Lev Tolstoi", "Léon Tolstoï"), ("Anton Tchekhov", "Anton Chekhov"),
     ("Ivan Tourgueniev", "Ivan Turgenev"), ("Mikhaïl Boulgakov", "Mikhail Bulgakov"), ("Nicolas Gogol", "Nikolai Gogol"),
     ("Iouri Gagarine", "Youri Gagarine")],
)  # fmt: skip
def test_same_person(a, b):
    assert len(resolve_authors(_usage([a, b]))[1]) == 1
    assert authors_match(a, b) or translit_key(a) != translit_key(b)


@pytest.mark.parametrize(
    "a,b",
    [("Charlotte Brontë", "Emily Brontë"), ("Isaac Asimov", "Janet Asimov"), ("Alexandre Dumas", "Alexandre Dumas fils"),
     ("John Smith", "Jane Smith"), ("Haruki Murakami", "Ryū Murakami"), ("Victor Hugo", "Hugo Pratt"),
     ("Christopher Tolkien", "J.R.R. Tolkien")],
)  # fmt: skip
def test_different_people(a, b):
    assert len(resolve_authors(_usage([a, b]))[1]) == 2


def test_user_choice_wins():
    from epub_librarian.core.text import compact

    usage = _usage(DOSTO)
    aliases = {compact("Dostoevsky, Fyodor"): "Dostoïevski, Fédor"}
    mapping, groups = resolve_authors(usage, aliases)
    assert set(mapping.values()) == {"Dostoïevski, Fédor"} and groups[0].user_choice


def test_library_folders_are_unified(tmp_path, smart_llm):
    for i, name in enumerate(DOSTO[:4]):
        make_epub(tmp_path / "src" / f"{i}.epub", title=f"Roman {i}", authors=[name], subjects=["Classique"],
                  identifier=f"urn:uuid:{i}")  # fmt: skip
    cfg = AppConfig()
    cfg.llm.provider = "none"
    cfg.confidence.review = 0.5
    svc = LibraryService(cfg, Database(tmp_path / "a.sqlite3"), None)
    plan = svc.preview(str(tmp_path / "src"), str(tmp_path / "lib"))
    folders = {tuple(p.folder_parts) for p in plan.proposals}
    assert len(folders) == 1, folders
    assert any("Auteur unifié" in n for p in plan.proposals for n in p.notes)
    # the original analysis is untouched (unification only affects the plan)
    assert len({tuple(c.authors) for c in svc.last_analysis.classifications.values()}) == 4

    # rename everywhere
    current = plan.proposals[0].classification.authors[0]
    assert svc.rename_author(current, "Fédor Dostoïevski") == 4
    plan = svc.build_plan(svc.last_analysis, str(tmp_path / "lib"), str(tmp_path / "src"))
    assert {p.folder_parts[-1] for p in plan.proposals} == {"Dostoïevski, Fédor"}

    cfg.organization.unify_authors = False
    plan = svc.build_plan(svc.last_analysis, str(tmp_path / "lib"), str(tmp_path / "src"))
    assert len({p.folder_parts[-1] for p in plan.proposals}) == 4
