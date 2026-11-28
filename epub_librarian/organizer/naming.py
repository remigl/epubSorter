"""Deterministic names: same classification -> same name, always."""

from __future__ import annotations

import re

from epub_librarian.config.settings import NamingSettings
from epub_librarian.core.models import Classification
from epub_librarian.metadata.authors import display_name
from epub_librarian.metadata.series import format_series_number
from epub_librarian.organizer.sanitize import sanitize_component, sanitize_filename

_TOKEN = re.compile(r"\{(\w+)\}")


def author_display(canonical: str, fmt: str = "first_last") -> str:
    """ "Dostoïevski, Fiodor" -> "Fiodor Dostoïevski" (or unchanged with fmt="last_first")."""
    return canonical if fmt == "last_first" else display_name(canonical)


def author_label(authors: list[str], settings: NamingSettings, unknown: str) -> str:
    if not authors:
        return unknown
    names = [author_display(a, settings.author_format) for a in authors]
    if len(names) <= settings.max_authors:
        return settings.authors_separator.join(names)
    return f"{names[0]} et al."


def render(template: str, values: dict[str, str]) -> str:
    out = _TOKEN.sub(lambda m: values.get(m.group(1), "") or "\x00", template)
    # remove empty tokens together with the separator next to them
    out = re.sub(r"\s*[-–,]?\s*\x00\s*[-–,]?\s*", " - ", out)
    out = re.sub(r"(?:\s+-\s+){2,}", " - ", out)
    return out.strip(" -–,")


def build_filename(
    cls: Classification,
    settings: NamingSettings,
    unknown_author: str,
    in_series_folder: bool = False,
    use_series_number: bool = True,
    max_len: int | None = None,
    ext: str = ".epub",
) -> str:
    number = format_series_number(cls.series_number, settings.number_padding) if use_series_number else ""
    values = {
        "author": author_label(cls.authors, settings, unknown_author),
        "authors": author_label(cls.authors, settings, unknown_author),
        "title": cls.title or "Sans titre",
        "subtitle": cls.subtitle or "",
        "series": cls.series or "",
        "series_number": number,
        "language": cls.language or "",
    }
    if cls.series and in_series_folder:
        template = settings.series_folder_template
    elif cls.series:
        template = settings.series_template
    else:
        template = settings.template
    stem = render(template, values)
    if (
        cls.series
        and values["title"]
        and stem.endswith(f"{cls.series} - {values['title']}")
        and cls.series == values["title"]
        and not number
    ):
        stem = stem[: -len(f" - {values['title']}")]  # "Dune - Dune" without number -> "Dune"
    return sanitize_filename(stem, ext, max_len or settings.max_filename_length)


def folder_name(name: str, max_len: int = 80) -> str:
    return sanitize_component(name, max_len)
