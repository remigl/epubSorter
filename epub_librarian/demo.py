"""A small, deliberately messy library of synthetic EPUBs and PDFs to try the application safely."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from epub_librarian.epub.synthetic import make_epub
from epub_librarian.pdf.synthetic import make_pdf

_SF = "Les vaisseaux quittèrent la station orbitale. L'empire galactique s'effondrait et les robots calculaient l'avenir. "
_FANTASY = "Le magicien leva son bâton. Les elfes et les nains marchaient vers la montagne du dragon. "
_CRIME = "L'inspecteur examina le corps. Le meurtre avait eu lieu dans la nuit, et le commissaire attendait des aveux. "
_HISTORY = "En 1789, la France entra en révolution. Les états généraux, la prise de la Bastille et la chute de la monarchie. "

BOOKS = [
    # (file name, kwargs)
    (
        "9782070360536.epub",
        dict(
            title="Fondation",
            authors=["Isaac Asimov"],
            isbn="9782070360536",
            series="Fondation",
            series_index=1,
            subjects=["Science-fiction"],
            body_text=_SF,
        ),
    ),
    (
        "Foundation - Isaac Asimov.epub",
        dict(
            title="Foundation",
            authors=["Asimov, Isaac"],
            language="en",
            series="Foundation",
            series_index=1,
            subjects=["Science Fiction"],
            identifier="urn:uuid:demo-2",
        ),
    ),
    (
        "livre_final.epub",
        dict(
            title="Fondation et Empire",
            authors=["ISAAC ASIMOV"],
            series="Fondation",
            series_index=2,
            subjects=["SF"],
            body_text=_SF,
            identifier="urn:uuid:demo-3",
        ),
    ),
    (
        "Tolkien - LOTR.epub",
        dict(
            title="La Communauté de l'Anneau",
            authors=["J.R.R. Tolkien"],
            series="Le Seigneur des Anneaux",
            series_index=1,
            subjects=["Fantasy"],
            body_text=_FANTASY,
            identifier="urn:uuid:demo-4",
        ),
    ),
    (
        "LOTR 2.epub",
        dict(
            title="Les Deux Tours",
            authors=["JRR Tolkien"],
            subjects=["Fantasy"],
            body_text=_FANTASY,
            identifier="urn:uuid:demo-5",
        ),
    ),
    (
        "IMG_3847.epub",
        dict(title="IMG_3847", authors=[], subjects=[], body_text=_FANTASY, identifier="urn:uuid:demo-6"),
    ),
    (
        "Dune 01.epub",
        dict(
            title="Dune",
            authors=["Frank Herbert"],
            subjects=["Science Fiction / Space Opera"],
            body_text=_SF,
            identifier="urn:uuid:demo-7",
        ),
    ),
    (
        "Herbert - Le Messie de Dune - Tome 2.epub",
        dict(
            title="Le Messie de Dune",
            authors=["Herbert, Frank"],
            subjects=["Science-fiction"],
            body_text=_SF,
            identifier="urn:uuid:demo-8",
        ),
    ),
    (
        "polar.epub",
        dict(
            title="Maigret et le Fantôme",
            authors=["Georges Simenon"],
            subjects=["Policier"],
            body_text=_CRIME,
            identifier="urn:uuid:demo-9",
        ),
    ),
    (
        "sans_titre.epub",
        dict(title=None, authors=[], subjects=[], body_text=_CRIME, identifier="urn:uuid:demo-10"),
    ),
    (
        "La Révolution française.epub",
        dict(
            title="La Révolution française",
            authors=["Albert Soboul"],
            subjects=["Histoire"],
            body_text=_HISTORY,
            identifier="urn:uuid:demo-11",
        ),
    ),
    (
        "Sapiens.epub",
        dict(
            title="Sapiens : Une brève histoire de l'humanité",
            authors=["Yuval Noah Harari"],
            subjects=["History"],
            body_text=_HISTORY,
            identifier="urn:uuid:demo-12",
        ),
    ),
    (
        "Méditations.epub",
        dict(
            title="Pensées pour moi-même",
            authors=["Marc Aurèle"],
            subjects=["Philosophie", "Stoïcisme"],
            identifier="urn:uuid:demo-13",
        ),
    ),
    (
        "cuisine.epub",
        dict(
            title="La Cuisine de nos grands-mères",
            authors=["Collectif"],
            subjects=["Cuisine", "Recettes"],
            identifier="urn:uuid:demo-14",
        ),
    ),
    (
        "Les Misérables - Victor Hugo.epub",
        dict(
            title="Les Misérables",
            authors=["Victor Hugo"],
            subjects=["Classique"],
            identifier="urn:uuid:demo-15",
        ),
    ),
    (
        "Harry Potter T03 - Le Prisonnier d'Azkaban.epub",
        dict(
            title="Harry Potter et le Prisonnier d'Azkaban",
            authors=["J.K. Rowling"],
            subjects=["Jeunesse", "Fantasy"],
            body_text=_FANTASY,
            identifier="urn:uuid:demo-16",
        ),
    ),
    (
        "Fichier: étrange? <nom>.epub",
        dict(
            title="Le Petit Prince",
            authors=["Antoine de Saint-Exupéry"],
            subjects=["Jeunesse"],
            identifier="urn:uuid:demo-17",
        ),
    ),
    # The same author spelled two different ways: one single folder.
    (
        "Crime et Châtiment.epub",
        dict(
            title="Crime et Châtiment",
            authors=["Fiodor Dostoïevski"],
            subjects=["Classique"],
            identifier="urn:uuid:demo-18",
        ),
    ),
    (
        "Karamazov.epub",
        dict(
            title="Les Frères Karamazov",
            authors=["Fyodor Dostoevsky"],
            subjects=["Classics"],
            identifier="urn:uuid:demo-19",
        ),
    ),
]


def make_demo_library(directory: str | os.PathLike) -> list[Path]:
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for name, kw in BOOKS:
        safe = name.replace(":", "-").replace("?", "").replace("<", "").replace(">", "")
        out.append(make_epub(d / safe, **kw))
    # an exact duplicate in a sub folder and a corrupted file
    (d / "Téléchargements").mkdir(exist_ok=True)
    shutil.copy(d / "9782070360536.epub", d / "Téléchargements" / "Fondation (copie).epub")
    out.append(d / "Téléchargements" / "Fondation (copie).epub")
    out.append(make_epub(d / "corrompu.epub", corrupt="truncated"))
    # PDFs: a clean one, the same book as an EPUB, Word junk metadata, a scan without text, a broken file.
    pdfs = d / "PDF"
    out.append(make_pdf(pdfs / "Le Comte de Monte-Cristo.pdf", title="Le Comte de Monte-Cristo",
                        author="Alexandre Dumas", keywords="Roman; Aventure", page_count=12))  # fmt: skip
    out.append(make_pdf(pdfs / "Sapiens (PDF).pdf", title="Sapiens", author="Yuval Noah Harari",
                        keywords="Histoire", isbn="9782226257017", pages=None, page_count=10))  # fmt: skip
    art = ("L'art de la guerre. Sun Tzu dit : la guerre est d'une importance vitale pour l'État. "
           "Connais ton ennemi et connais-toi toi-même. Le général habile soumet l'ennemi sans combat. ")  # fmt: skip
    out.append(make_pdf(pdfs / "doc_final_v2.pdf", title="Microsoft Word - doc_final_v2.doc", author="Administrator",
                        pages=["", *[art * 10 for _ in range(8)]]))  # fmt: skip
    out.append(make_pdf(pdfs / "scan_0042.pdf", title=None, author=None, scanned=True, page_count=4))
    out.append(make_pdf(pdfs / "abime.pdf", corrupt=True))
    return out
