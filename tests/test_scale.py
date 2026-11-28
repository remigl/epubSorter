"""Volume: thousands of files must stay fast, and a re-scan must use the cache."""

import os
import time

import pytest

from epub_librarian.config.settings import AppConfig
from epub_librarian.core.services import LibraryService
from epub_librarian.database.db import Database
from epub_librarian.epub.synthetic import EpubSpec, make_epub

N = int(os.environ.get("EPUB_LIBRARIAN_SCALE_N", "2000"))
GENRES = [
    "Science-fiction",
    "Fantasy",
    "Policier",
    "Histoire",
    "Philosophie",
    "Romance",
    "Thriller",
    "Cuisine",
]


@pytest.mark.slow
def test_thousands_of_books(tmp_path):
    src = tmp_path / "src"
    for i in range(N):
        spec = EpubSpec(
            title=f"Livre numéro {i}", authors=[f"Auteur{i % 150} Nom{i % 150}"], subjects=[GENRES[i % len(GENRES)]],
            chapter_count=2, chapter_paragraphs=2, cover=i % 3 == 0, identifier=f"urn:uuid:{i}",
        )  # fmt: skip
        make_epub(src / f"dossier{i % 20}" / f"fichier_{i}.epub", spec)
    cfg = AppConfig()
    cfg.llm.provider = "none"
    db = Database(tmp_path / "scale.sqlite3")
    svc = LibraryService(cfg, db, None)

    t0 = time.monotonic()
    res = svc.analyze(str(src))
    first = time.monotonic() - t0
    assert len(res.books) == N and not res.scan.errors

    t0 = time.monotonic()
    plan = svc.build_plan(svc.analyze(str(src)), str(tmp_path / "lib"), str(src))
    second = time.monotonic() - t0
    assert plan.stats()["total"] == N
    assert len({p.destination_path for p in plan.proposals}) == N  # no two books share a destination
    folders = {tuple(p.folder_parts[:2]) for p in plan.proposals}
    assert len(folders) <= 12  # controlled taxonomy: no folder explosion
    print(f"\n{N} livres : 1re analyse {first:.1f}s, 2e (cache) {second:.1f}s")
    assert second < first
    assert first < 120
