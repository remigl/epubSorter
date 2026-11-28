"""Shared fixtures. No test touches the network or the user's real folders."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("EPUB_LIBRARIAN_HOME", str(ROOT / ".pytest_cache" / "app-home"))

from epub_librarian.config.settings import AppConfig  # noqa: E402
from epub_librarian.core.logging_setup import setup_logging  # noqa: E402
from epub_librarian.database.db import Database  # noqa: E402
from epub_librarian.epub.synthetic import make_epub  # noqa: E402
from epub_librarian.llm.mock import MockProvider  # noqa: E402

setup_logging(console=False)

FIXTURES = ROOT / "tests" / "fixtures"

# What a good local model would answer for the books of the demo / e2e library.
KNOWLEDGE = {
    "fondation et empire": dict(
        title="Fondation et Empire",
        authors=["Isaac Asimov"],
        type="fiction",
        genre="scifi",
        series="Fondation",
        series_number=2,
        original_title="Foundation and Empire",
        language="fr",
    ),
    "fondation": dict(
        title="Fondation",
        authors=["Isaac Asimov"],
        type="fiction",
        genre="scifi",
        series="Fondation",
        series_number=1,
        original_title="Foundation",
        language="fr",
    ),
    "foundation": dict(
        title="Foundation",
        authors=["Isaac Asimov"],
        type="fiction",
        genre="scifi",
        series="Foundation",
        series_number=1,
        language="en",
    ),
    "communaute de l anneau": dict(
        title="La Communauté de l'Anneau",
        authors=["J.R.R. Tolkien"],
        type="fiction",
        genre="fantasy",
        series="Le Seigneur des Anneaux",
        series_number=1,
        original_title="The Fellowship of the Ring",
    ),
    "deux tours": dict(
        title="Les Deux Tours",
        authors=["J.R.R. Tolkien"],
        type="fiction",
        genre="fantasy",
        series="Le Seigneur des Anneaux",
        series_number=2,
        original_title="The Two Towers",
    ),
    "messie de dune": dict(
        title="Le Messie de Dune",
        authors=["Frank Herbert"],
        type="fiction",
        genre="scifi",
        series="Dune",
        series_number=2,
        subgenres=["Space Opera"],
    ),
    "dune": dict(
        title="Dune",
        authors=["Frank Herbert"],
        type="fiction",
        genre="Space Opera",
        series="Dune",
        series_number=1,
    ),
    "maigret": dict(
        title="Maigret et le Fantôme",
        authors=["Georges Simenon"],
        type="fiction",
        genre="crime",
        series="Maigret",
        series_number=None,
    ),
    "revolution francaise": dict(
        title="La Révolution française", authors=["Albert Soboul"], type="nonfiction", genre="history"
    ),
    "sapiens": dict(
        title="Sapiens",
        authors=["Yuval Noah Harari"],
        type="nonfiction",
        genre="history",
        subtitle="Une brève histoire de l'humanité",
    ),
    "pensees pour moi meme": dict(
        title="Pensées pour moi-même", authors=["Marc Aurèle"], type="nonfiction", genre="philosophy"
    ),
    "miserables": dict(title="Les Misérables", authors=["Victor Hugo"], type="fiction", genre="literary"),
    "petit prince": dict(
        title="Le Petit Prince", authors=["Antoine de Saint-Exupéry"], type="fiction", genre="youth"
    ),
    "prisonnier d azkaban": dict(
        title="Harry Potter et le Prisonnier d'Azkaban",
        authors=["J.K. Rowling"],
        type="fiction",
        genre="fantasy",
        series="Harry Potter",
        series_number=3,
    ),
    "cuisine de nos grands meres": dict(
        title="La Cuisine de nos grands-mères", authors=[], type="nonfiction", genre="cooking"
    ),
    "crime et chatiment": dict(
        title="Crime et Châtiment", authors=["Fiodor Dostoïevski"], type="fiction", genre="literary"
    ),
    "freres karamazov": dict(
        title="Les Frères Karamazov", authors=["Fyodor Dostoevsky"], type="fiction", genre="literary"
    ),
    "comte de monte cristo": dict(
        title="Le Comte de Monte-Cristo", authors=["Alexandre Dumas"], type="fiction", genre="adventure"
    ),
    "art de la guerre": dict(
        title="L'Art de la guerre",
        authors=["Sun Tzu"],
        type="nonfiction",
        genre="philosophy",
        original_title="Sunzi bingfa",
    ),
    "magicien leva son baton": dict(
        title="Le Bâton du Magicien",
        authors=["Inconnu Anonyme"],
        type="fiction",
        genre="fantasy",
        confidence=0.6,
    ),
}


def smart_responder(prompt: str):
    from epub_librarian.core.text import fold

    data_part = prompt.split("Return the JSON object now.")[0]
    m = re.search(r"Book file data:\s*(\{.*?\n\})", data_part, re.S)
    meta = json.loads(m.group(1)) if m else {}
    hay = fold(" ".join([str(meta.get("title") or ""), meta.get("file_name", "")]))
    hay_all = fold(data_part)
    for key in sorted(KNOWLEDGE, key=len, reverse=True):
        if key in hay or ("Analysis level 2" in prompt and key in hay_all):
            info = dict(KNOWLEDGE[key])
            conf = info.pop("confidence", 0.95)
            base = {
                "title": None,
                "subtitle": None,
                "original_title": None,
                "authors": [],
                "language": "fr",
                "type": "unknown",
                "genre": None,
                "subgenres": [],
                "topics": [],
                "series": None,
                "series_number": None,
                "suggested_folder": [],
                "suggested_filename": None,
                "confidence": conf,
                "reason": "Connu du modèle de test.",
            }
            base.update(info)
            base["field_confidence"] = {
                k: conf for k in ["title", "authors", "type", "genre", "series", "series_number"]
            }
            return base
    return {
        "title": meta.get("title"),
        "authors": meta.get("authors", []),
        "type": "unknown",
        "genre": None,
        "confidence": 0.2,
        "field_confidence": {},
        "reason": "Livre inconnu.",
    }


@pytest.fixture
def config() -> AppConfig:
    return AppConfig()


@pytest.fixture
def db(tmp_path) -> Database:
    d = Database(tmp_path / "test.sqlite3")
    yield d
    d.close()


@pytest.fixture
def smart_llm() -> MockProvider:
    return MockProvider(smart_responder)


@pytest.fixture
def epub_factory(tmp_path):
    def make(name: str = "book.epub", folder: str = "src", **kw):
        return make_epub(tmp_path / folder / name, **kw)

    return make
