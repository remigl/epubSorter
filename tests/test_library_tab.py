"""Library tab: browse the organised library, correct books, files follow (metadata + folders)."""

import os

import pytest
from conftest import smart_responder

from epub_librarian.config.settings import AppConfig
from epub_librarian.core.models import ProposalAction
from epub_librarian.core.services import LibraryService
from epub_librarian.database.db import Database
from epub_librarian.demo import make_demo_library
from epub_librarian.formats import read_metadata
from epub_librarian.llm.mock import MockProvider


@pytest.fixture
def organised(tmp_path):
    src, dst = tmp_path / "Livres", tmp_path / "Bibliotheque"
    make_demo_library(src)
    llm = MockProvider(smart_responder)
    svc = LibraryService(AppConfig(), Database(tmp_path / "app.sqlite3"), llm)
    plan = svc.preview(str(src), str(dst))
    for q in plan.proposals:
        q.selected = q.action == ProposalAction.MOVE
    assert svc.apply_plan(plan).failed == 0
    return svc, llm, str(dst)


def _rel(state, p):
    return os.path.relpath(p, state.root)


def _find(state, title):
    return next(b for b in state.analysis.books if state.analysis.classifications[b.sha256].title == title)


def test_load_library_reuses_the_analyses_and_everything_is_in_place(organised):
    svc, llm, root = organised
    calls = len(llm.calls)
    state = svc.load_library(root)
    assert len(llm.calls) == calls  # cached: no new LLM call, even after the metadata were rewritten
    assert len(state.analysis.books) >= 15
    assert all(
        p.action == ProposalAction.NONE
        for p in state.plan.proposals
        if p.classification and p.level.value == "high"
    )
    assert svc.last_analysis is not state.analysis  # the Organisation tab keeps its own analysis


def test_changing_the_genre_moves_the_book_and_rewrites_its_metadata(organised):
    svc, _, root = organised
    state = svc.load_library(root)
    b = _find(state, "Le Petit Prince")
    assert _rel(state, b.path).startswith("Jeunesse")
    res = svc.edit_library(state, {b.sha256: {"book_type": "fiction", "genre": "literary"}})
    assert res.apply.failed == 0 and len(res.moved) == 1
    new = res.moved[0][1]
    assert _rel(state, new) == os.path.join("Littérature", "Antoine de Saint-Exupéry", "Le Petit Prince.epub")
    m = read_metadata(new)
    assert "Littérature générale" in m.subjects and "Jeunesse" not in m.subjects
    assert not os.path.exists(os.path.join(root, "Jeunesse"))  # emptied folder removed

    again = svc.load_library(root)  # the correction is kept (new file hash)
    c = again.analysis.classifications[_find(again, "Le Petit Prince").sha256]
    assert c.genre == "literary" and c.user_edited
    assert again.proposal(new).action == ProposalAction.NONE

    undo = svc.undo()
    assert undo.failed == 0 and os.path.isfile(b.path) and not os.path.exists(new)
    assert "Jeunesse" in read_metadata(b.path).subjects


def test_metadata_only_change_keeps_the_file_in_place(organised):
    svc, _, root = organised
    state = svc.load_library(root)
    b = _find(state, "Le Petit Prince")
    res = svc.edit_library(state, {b.sha256: {"language": "en"}})
    assert res.moved == [] and res.metadata_only == 1 and os.path.isfile(b.path)
    assert read_metadata(b.path).language == "en"


def test_volumes_follow_and_author_rename_moves_all_books(organised):
    svc, _, root = organised
    state = svc.load_library(root)
    tome1 = _find(state, "La Communauté de l'Anneau")
    res = svc.edit_library(state, {tome1.sha256: {"book_type": "fiction", "genre": "adventure"}})
    assert res.apply.failed == 0
    tolkien = [p for _, p in res.moved if "Tolkien" in p]
    assert len(tolkien) >= 2 and all(_rel(state, p).startswith("Littérature") for p in tolkien)

    state = svc.load_library(root)
    karamazov = _find(state, "Les Frères Karamazov")
    current = state.analysis.classifications[karamazov.sha256].authors[0]
    res = svc.edit_library(state, {}, renames=[(current, "Fédor Dostoïevski")])
    moved = [p for _, p in res.moved]
    assert len(moved) >= 2 and all(os.sep + "Fédor Dostoïevski" + os.sep in p for p in moved)
    assert all(read_metadata(p).authors == ["Fédor Dostoïevski"] for p in moved)
