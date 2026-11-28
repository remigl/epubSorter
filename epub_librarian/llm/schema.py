"""Strict JSON schema of the LLM answer + coercion of the usual small deviations."""

from __future__ import annotations

import re
from typing import Any

from jsonschema import Draft202012Validator

from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.metadata.language import normalize_language
from epub_librarian.metadata.series import parse_number

FIELD_KEYS = ["title", "authors", "type", "genre", "series", "series_number"]

_NULLISH = {"", "null", "none", "n/a", "na", "unknown", "inconnu", "aucun", "aucune", "-", "?"}


def build_schema(taxonomy: Taxonomy) -> dict[str, Any]:
    nullable_str = {"type": ["string", "null"]}
    conf = {"type": "number", "minimum": 0, "maximum": 1}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "additionalProperties": False,
        "required": [
            "title",
            "subtitle",
            "original_title",
            "authors",
            "language",
            "type",
            "genre",
            "subgenres",
            "topics",
            "series",
            "series_number",
            "suggested_folder",
            "suggested_filename",
            "field_confidence",
            "confidence",
            "reason",
        ],  # fmt: skip
        "properties": {
            "title": nullable_str,
            "subtitle": nullable_str,
            "original_title": nullable_str,
            "authors": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
            "language": nullable_str,
            "type": {"type": "string", "enum": taxonomy.type_ids},
            "genre": {"type": ["string", "null"], "enum": [*taxonomy.genre_ids(), None]},
            "subgenres": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
            "topics": {"type": "array", "items": {"type": "string"}, "maxItems": 15},
            "series": nullable_str,
            "series_number": {"type": ["number", "null"], "minimum": 0, "maximum": 999},
            "suggested_folder": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
            "suggested_filename": nullable_str,
            "field_confidence": {
                "type": "object",
                "additionalProperties": False,
                "required": FIELD_KEYS,
                "properties": {k: conf for k in FIELD_KEYS},
            },
            "confidence": conf,
            "reason": {"type": "string"},
        },
    }


NOTES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["notes"],
    "properties": {"notes": {"type": "string"}},
}


def _s(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, (list, tuple)):
        v = v[0] if v else None
        if v is None:
            return None
    s = str(v).strip()
    return None if s.lower() in _NULLISH else s


def _conf(v: Any, default: float = 0.5) -> float:
    if v is None:
        return default
    if isinstance(v, str):
        m = re.search(r"\d+(?:[.,]\d+)?", v)
        if not m:
            return default
        f = float(m.group(0).replace(",", "."))
        if "%" in v or f > 1:
            f /= 100
    else:
        try:
            f = float(v)
        except (TypeError, ValueError):
            return default
        if f > 1:
            f /= 100
    return max(0.0, min(1.0, f))


def _str_list(v: Any, limit: int) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        v = re.split(r"\s*(?:;|,|\n)\s*", v)
    if not isinstance(v, (list, tuple)):
        return []
    out = []
    for x in v:
        s = _s(x)
        if s and s not in out:
            out.append(s)
    return out[:limit]


def coerce(data: dict[str, Any], taxonomy: Taxonomy) -> dict[str, Any]:
    """Fix the common deviations of small models (types, enums, percentages...)."""
    out: dict[str, Any] = {}
    out["title"] = _s(data.get("title"))
    out["subtitle"] = _s(data.get("subtitle"))
    out["original_title"] = _s(data.get("original_title"))
    authors = data.get("authors", data.get("author"))
    if isinstance(authors, str):
        from epub_librarian.metadata.authors import split_authors

        authors = split_authors(authors)
    out["authors"] = _str_list(authors, 10)
    out["language"] = normalize_language(_s(data.get("language")))

    subgenres = _str_list(data.get("subgenres") or data.get("genres"), 10)
    raw_type = _s(data.get("type"))
    raw_genre = _s(data.get("genre"))
    if raw_genre is None and isinstance(data.get("genres"), list) and data["genres"]:
        raw_genre = _s(data["genres"][0])
    type_id = (
        raw_type.lower()
        if raw_type and raw_type.lower() in taxonomy.type_ids
        else taxonomy.resolve_type(raw_type)
    )
    genre_id: str | None = None
    if raw_genre:
        if raw_genre.lower() in taxonomy.genre_ids():
            genre_id = raw_genre.lower()
        else:
            hit = taxonomy.resolve_genre(raw_genre, type_id)
            if hit:
                genre_id = hit[1]
                type_id = type_id or hit[0]
            if raw_genre not in subgenres:
                subgenres.insert(0, raw_genre)
    if genre_id is None:
        for sg in subgenres:  # maybe the model put the genre in the list only
            hit = taxonomy.resolve_genre(sg, type_id)
            if hit and (type_id is None or hit[0] == type_id):
                genre_id, type_id = hit[1], type_id or hit[0]
                break
    if type_id is None and raw_type:
        hit = taxonomy.resolve_genre(raw_type)  # "type": "Science-Fiction"
        if hit:
            type_id, genre_id = hit[0], genre_id or hit[1]
    out["type"] = type_id or "unknown"
    out["genre"] = genre_id
    out["subgenres"] = subgenres[:10]
    out["topics"] = _str_list(data.get("topics"), 15)

    out["series"] = _s(data.get("series"))
    num = data.get("series_number", data.get("series_index"))
    if isinstance(num, (int, float)) and not isinstance(num, bool):
        n = float(num)
    else:
        s = _s(num)
        n = None
        if s:
            m = re.search(r"\d{1,3}(?:[.,]\d)?", s)
            n = float(m.group(0).replace(",", ".")) if m else parse_number(s)
    out["series_number"] = n if n is not None and 0 <= n <= 999 else None
    if out["series"] is None and out["series_number"] is not None and n == 0:
        out["series_number"] = None

    sf = data.get("suggested_folder")
    out["suggested_folder"] = _str_list(sf.split("/") if isinstance(sf, str) else sf, 6)
    out["suggested_filename"] = _s(data.get("suggested_filename"))

    global_conf = _conf(data.get("confidence"), 0.5)
    fc_raw = data.get("field_confidence") or data.get("confidences") or {}
    if not isinstance(fc_raw, dict):
        fc_raw = {}
    out["field_confidence"] = {k: _conf(fc_raw.get(k), global_conf) for k in FIELD_KEYS}
    out["confidence"] = global_conf
    out["reason"] = (_s(data.get("reason")) or "")[:500]
    return out


def validate(data: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    validator = Draft202012Validator(schema)
    return [f"{'/'.join(map(str, e.path)) or '<racine>'}: {e.message}" for e in validator.iter_errors(data)]
