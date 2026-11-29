"""Classification engine: rules + metadata + heuristics + (optionally) a local LLM.

Escalation:
  level 0  heuristics only (skipped LLM when metadata are already conclusive)
  level 1  LLM on metadata only
  level 2  LLM on metadata + representative excerpts   (if level 1 is not conclusive)
  level 3  LLM on notes taken over the whole text      (only if still below the review threshold)

The LLM output is validated (JSON schema), repaired, retried once, and in the end only used as
*one more candidate* in a deterministic fusion. If the LLM is down, the engine silently falls
back to heuristics.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Any

from epub_librarian.classifier.fusion import (
    Candidate,
    FieldDecision,
    combine_final,
    fuse,
    same_number,
    same_title,
)
from epub_librarian.classifier.heuristics import Fields, heuristic_candidates, metadata_is_sufficient
from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.config.settings import AppConfig
from epub_librarian.core.errors import LLMError, LLMResponseError, LLMUnavailableError
from epub_librarian.core.events import CancelToken
from epub_librarian.core.logging_setup import get_logger
from epub_librarian.core.models import BookFile, Classification
from epub_librarian.database.db import Database
from epub_librarian.formats import samples as build_samples
from epub_librarian.formats import text_chunks as full_text_chunks
from epub_librarian.llm.base import LocalLLMProvider
from epub_librarian.llm.json_repair import parse_llm_json
from epub_librarian.llm.prompts import PROMPT_VERSION, build_prompt, notes_prompt, prompt_hash, system_prompt
from epub_librarian.llm.schema import NOTES_SCHEMA, build_schema, coerce, validate
from epub_librarian.metadata.authors import authors_match, normalize_author_list

log = get_logger("classifier")

ANALYZER_VERSION = 1
MAX_CONSECUTIVE_FAILURES = 3

OVERRIDABLE = ("title", "authors", "book_type", "genre", "series", "series_number", "language", "isbn")


def _same_authors(a: list[str], b: list[str]) -> bool:
    return bool(a and b) and authors_match(a[0], b[0])


class ClassificationEngine:
    def __init__(
        self,
        config: AppConfig,
        taxonomy: Taxonomy,
        db: Database | None = None,
        provider: LocalLLMProvider | None = None,
    ) -> None:
        self.config = config
        self.taxonomy = taxonomy
        self.db = db
        self.provider = provider
        self.schema = build_schema(taxonomy)
        self.system = system_prompt(taxonomy)
        self._lock = threading.Lock()
        self._consecutive_failures = 0
        self.llm_disabled_reason: str | None = None
        self.stats: dict[str, float] = {
            "llm_calls": 0, "cache_hits": 0, "invalid_json": 0, "fallbacks": 0,
            "llm_seconds": 0.0, "llm_books": 0, "sibling_reuse": 0, "skipped_llm": 0,
        }  # fmt: skip
        # Books already classified with high confidence in this run, by ISBN and by title + author:
        # another file of the same book (EPUB + PDF, second edition...) reuses that result.
        self._siblings: dict[str, tuple[Classification, set[float]]] = {}
        self.known_surnames: set[str] = db.known_surnames() if db else set()

    # ------------------------------------------------------------------ identity
    def classifier_key(self) -> str:
        a = self.config.analysis
        payload = {
            "v": ANALYZER_VERSION,
            "p": PROMPT_VERSION,
            "model": self.provider.model_id if self.provider else "none",
            "tax": self.taxonomy.fingerprint(),
            "levels": [
                a.level2_enabled,
                a.level3_enabled,
                a.sample_chars,
                a.level3_max_chunks,
                a.level3_chunk_chars,
            ],
            "trust": a.llm_trust,
            "skip": a.skip_llm_when_metadata_sufficient,
            "thr": [self.config.confidence.automatic, self.config.confidence.review],
        }
        return hashlib.sha1(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]

    @property
    def llm_active(self) -> bool:
        return self.provider is not None and self.llm_disabled_reason is None

    # ------------------------------------------------------------------ main entry
    def classify(
        self, book: BookFile, cancel: CancelToken | None = None, force: bool = False
    ) -> Classification:
        key = self.classifier_key()
        if not force and self.db is not None:
            cached = self.db.get_classification(book.sha256, key)
            if cached is not None:
                if cached.llm_used:
                    self._register_sibling(cached, book)
                with self._lock:
                    self.stats["cached"] = self.stats.get("cached", 0) + 1
                return cached
        cls = self._classify(book, cancel)
        degraded = any("LLM indisponible" in w for w in cls.warnings)
        if self.db is not None and not degraded:
            # A degraded result (LLM down) is not cached: it will be retried next time.
            self.db.save_classification(book.sha256, cls, key)
        return cls

    def _classify(self, book: BookFile, cancel: CancelToken | None) -> Classification:
        if not book.is_valid:
            return Classification(
                book_type="unknown", confidence=0.0, reason=f"Fichier illisible : {book.error}",
                warnings=["Fichier corrompu, illisible ou protégé : il ne sera pas déplacé"],
            )  # fmt: skip
        fields, extra = heuristic_candidates(book, self.taxonomy, self.known_surnames)
        best = self._decide(book, fields, extra, None, level=0)
        auto = self.config.confidence.automatic
        review = self.config.confidence.review
        a = self.config.analysis

        if not self.llm_active:
            if self.provider is not None:
                best.warnings.append("LLM indisponible : classement basé sur les métadonnées seules")
            return best
        if a.skip_llm_when_metadata_sufficient and best.confidence >= auto:
            log.debug("Metadata conclusive, LLM skipped: %s", book.filename)
            self.stats["skipped_llm"] += 1
            return best

        found = self._find_sibling(best, book)
        if found is not None:
            sibling, by_isbn = found
            reused = self._decide(book, self._with_sibling(fields, sibling, by_isbn), extra, None, level=0)
            if reused.confidence >= auto:
                reused.reason = "Même livre qu'un autre fichier déjà analysé — " + (sibling.reason or "")
                reused.sources["sibling"] = sibling.title or ""
                self.stats["sibling_reuse"] += 1
                log.debug("Classification reused from the same book: %s", book.filename)
                return reused

        level = 1 if (metadata_is_sufficient(book) or not a.level2_enabled) else 2
        while level <= 3:
            if cancel:
                cancel.raise_if_cancelled()
            calls_before = self._consecutive_failures
            llm = self._ask_level(book, level)
            if llm is None and self._consecutive_failures > calls_before:
                best.warnings.append("LLM indisponible : classement basé sur les métadonnées seules")
                break
            if llm is not None:
                cls = self._decide(book, fields, extra, llm, level)
                if cls.confidence >= best.confidence or best.analysis_level == 0:
                    best = cls
            if best.confidence >= auto:
                break
            if level == 1 and a.level2_enabled:
                level = 2
            elif level == 2 and a.level3_enabled and best.confidence < review:
                level = 3
            else:
                break
        if best.llm_used:
            log.info(
                "LLM classification completed: %.2f (level %d) %s",
                best.confidence,
                best.analysis_level,
                book.filename,
            )
            with self._lock:
                self.stats["llm_books"] += 1
            self._register_sibling(best, book)
        return best

    # ------------------------------------------------------------------ same book, other file
    @staticmethod
    def _sibling_keys(c: Classification) -> list[str]:
        keys = []
        if c.isbn:
            keys.append(f"isbn:{c.isbn}")
        if c.title and c.authors:
            from epub_librarian.metadata.authors import surname_translit_key
            from epub_librarian.metadata.titles import title_key

            tk = title_key(c.title)
            if len(tk) >= 3:
                keys.append(f"ta:{tk}|{surname_translit_key(c.authors[0])}|{c.language or ''}")
        return keys

    @staticmethod
    def _volume_marks(c: Classification, book: BookFile) -> set[float]:
        import os

        from epub_librarian.metadata.series import volume_marks

        marks = volume_marks(c.title, os.path.splitext(book.filename)[0])
        if c.series_number is not None:
            marks.add(float(c.series_number))
        return marks

    def _register_sibling(self, c: Classification, book: BookFile) -> None:
        if c.confidence < self.config.confidence.automatic:
            return
        marks = self._volume_marks(c, book)
        with self._lock:
            for k in self._sibling_keys(c):
                self._siblings.setdefault(k, (c, marks))

    def _find_sibling(self, c: Classification, book: BookFile) -> tuple[Classification, bool] | None:
        """Returns (sibling, matched_by_isbn). Two volumes of one work (same ISBN for the set,
        same title) are never siblings."""
        # Only trust the title / author keys of this file when they are reasonably sure.
        if c.confidences.get("title", 0) < 0.6 or c.confidences.get("authors", 0) < 0.6:
            keys = [k for k in self._sibling_keys(c) if k.startswith("isbn:")]
        else:
            keys = self._sibling_keys(c)
        mine = self._volume_marks(c, book)
        with self._lock:
            for k in keys:
                if k in self._siblings:
                    sib, marks = self._siblings[k]
                    if mine and marks and not (mine & marks):
                        continue
                    return sib, k.startswith("isbn:")
        return None

    @staticmethod
    def _with_sibling(fields: Fields, s: Classification, by_isbn: bool) -> Fields:
        out: Fields = {k: list(v) for k, v in fields.items()}
        conf = s.confidences

        def add(key: str, value: Any, c: float) -> None:
            if value not in (None, "", []):
                # same book (same ISBN, or same title + author + language): same trust as its own analysis
                out.setdefault(key, []).append(Candidate(value, c, "sibling"))

        add("title", s.title, conf.get("title", s.confidence))
        add("authors", s.authors, conf.get("authors", s.confidence))
        add("type", s.book_type if s.book_type != "unknown" else None, conf.get("type", s.confidence))
        add("genre", s.genre, conf.get("genre", s.confidence))
        add("series", s.series, conf.get("series", 0.0))
        if (
            s.series and by_isbn
        ):  # two volumes can share a title ("Œuvres complètes"): only an ISBN proves the number
            add("series_number", s.series_number, conf.get("series_number", 0.0))
        add("language", s.language, conf.get("language", 0.0))
        return out

    # ------------------------------------------------------------------ LLM calls
    def _sample_budget(self, book: BookFile, level: int, share: float = 1.0) -> int:
        """Excerpt size that keeps the prompt inside the (fixed) context window."""
        assert self.provider is not None
        base = len(build_prompt(book, level))
        room = self.provider.prompt_budget_chars(self.system) - base - 600  # toc / labels overhead
        return max(800, min(int(self.config.analysis.sample_chars * share), room))

    def _ask_level(self, book: BookFile, level: int) -> dict[str, Any] | None:
        samples = notes = None
        if level == 2:
            samples = build_samples(book.path, self._sample_budget(book, 2))
        elif level == 3:
            chunks = full_text_chunks(
                book.path, self.config.analysis.level3_chunk_chars, self.config.analysis.level3_max_chunks
            )
            notes = []
            for i, ch in enumerate(chunks, 1):
                n = self._ask_notes(book, ch, i, len(chunks))
                if n:
                    notes.append(n)
                if not self.llm_active:
                    return None
            samples = build_samples(book.path, max(500, self._sample_budget(book, 3, 0.5) - 700 * len(notes)))
        prompt = build_prompt(book, level, samples, notes)
        budget = self.provider.prompt_budget_chars(self.system) if self.provider else len(prompt)
        if (
            len(prompt) > budget
        ):  # last safety net: never overflow the context (it would drop the instructions)
            prompt = prompt[: budget - 40] + "\n\nReturn the JSON object now."
        return self._ask(book, level, prompt)

    def _ask_notes(self, book: BookFile, chunk: str, i: int, total: int) -> str | None:
        assert self.provider is not None
        prompt = notes_prompt(chunk[: self.provider.prompt_budget_chars(None) - 400], i, total)
        raw = self._call(book, 30 + i, prompt, NOTES_SCHEMA, system=None)
        if raw is None:
            return None
        try:
            data = parse_llm_json(raw)
        except LLMResponseError:
            return None
        notes = data.get("notes")
        return str(notes)[:600] if notes else None

    def _call(self, book: BookFile, level: int, prompt: str, schema: dict, system: str | None) -> str | None:
        """One raw call, with cache and circuit breaker. Returns raw text or None."""
        assert self.provider is not None
        ph = prompt_hash(system or "", prompt)
        if self.db is not None:
            cached = self.db.get_llm_response(book.sha256, level, self.provider.model_id, ph)
            if cached is not None:
                self.stats["cache_hits"] += 1
                return cached.get("raw")
        if not self.llm_active:
            return None
        t0 = time.monotonic()
        try:
            raw = self.provider.analyze(prompt, system=system, schema=schema)
        except LLMUnavailableError as e:
            with self._lock:
                self._consecutive_failures += 1
                if (
                    self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES
                    and self.llm_disabled_reason is None
                ):
                    self.llm_disabled_reason = str(e)
                    log.warning(
                        "LLM disabled for this run after %d failures: %s", self._consecutive_failures, e
                    )
            log.warning("LLM unavailable for %s: %s", book.filename, e)
            return None
        except LLMError as e:
            log.warning("LLM error for %s: %s", book.filename, e)
            return None
        with self._lock:
            self._consecutive_failures = 0
            self.stats["llm_calls"] += 1
            self.stats["llm_seconds"] += time.monotonic() - t0
        if self.db is not None:
            self.db.save_llm_response(
                book.sha256, level, self.provider.model_id, ph, {"raw": raw}, time.monotonic() - t0
            )
        return raw

    def _ask(self, book: BookFile, level: int, prompt: str) -> dict[str, Any] | None:
        attempts = 1 + self.config.llm.max_retries
        current = prompt
        for attempt in range(attempts):
            raw = self._call(
                book, level if attempt == 0 else level + 10 * attempt, current, self.schema, self.system
            )
            if raw is None:
                return None
            try:
                data = coerce(parse_llm_json(raw), self.taxonomy)
                errors = validate(data, self.schema)
            except LLMResponseError as e:
                errors = [str(e)]
                data = None
            if not errors and data is not None:
                return data
            self.stats["invalid_json"] += 1
            log.warning(
                "Invalid LLM JSON for %s (attempt %d): %s", book.filename, attempt + 1, "; ".join(errors[:3])
            )
            current = (
                prompt
                + "\n\nYour previous answer was invalid: "
                + "; ".join(errors[:4])
                + "\nAnswer again with ONLY a JSON object that matches the schema exactly."
            )
        self.stats["fallbacks"] += 1
        return None

    # ------------------------------------------------------------------ fusion
    def _llm_candidates(self, llm: dict[str, Any], level: int) -> Fields:
        trust = self.config.analysis.llm_trust
        fc = llm.get("field_confidence", {})
        g = float(llm.get("confidence", 0.5))
        src = f"llm{level}"

        def c(key: str) -> float:
            return float(fc.get(key, g)) * trust

        out: Fields = {
            k: []
            for k in ("title", "authors", "type", "genre", "series", "series_number", "language", "isbn")
        }
        if llm.get("title"):
            out["title"].append(Candidate(llm["title"], c("title"), src))
        authors = normalize_author_list(llm.get("authors") or [])
        if authors:
            out["authors"].append(Candidate(authors, c("authors"), src))
        if llm.get("type") and llm["type"] != "unknown":
            out["type"].append(Candidate(llm["type"], c("type"), src))
        if llm.get("genre"):
            out["genre"].append(Candidate(llm["genre"], c("genre"), src))
        if llm.get("series"):
            out["series"].append(Candidate(llm["series"], c("series"), src))
        if llm.get("series_number") is not None and llm.get("series"):
            out["series_number"].append(Candidate(float(llm["series_number"]), c("series_number"), src))
        if llm.get("language"):
            out["language"].append(Candidate(llm["language"], g * trust * 0.9, src))
        return out

    def _decide(
        self, book: BookFile, fields: Fields, extra: dict, llm: dict[str, Any] | None, level: int
    ) -> Classification:
        merged: Fields = {k: list(v) for k, v in fields.items()}
        if llm is not None:
            for k, v in self._llm_candidates(llm, level).items():
                merged.setdefault(k, []).extend(v)

        title = fuse(merged["title"], same_title)
        authors = fuse(merged["authors"], _same_authors)
        # A book can legitimately belong to two genres (youth + fantasy): milder conflict penalty.
        genre = fuse(merged["genre"], conflict_weight=0.35)
        type_cands = list(merged["type"])
        if genre is not None:
            implied = self.taxonomy.genre_type(genre.value)
            if implied:
                type_cands.append(Candidate(implied, genre.confidence * 0.9, "genre"))
        btype = fuse(type_cands)
        series = fuse(merged["series"], same_title)
        number = fuse(merged["series_number"], same_number)
        language = fuse(merged["language"])
        isbn = fuse(merged["isbn"])

        type_id = btype.value if btype else "unknown"
        warnings: list[str] = []
        genre_id = genre.value if genre else None
        genre_conf = genre.confidence if genre else 0.0
        if genre_id and self.taxonomy.genre_type(genre_id) != type_id:
            warnings.append(f"Genre « {genre_id} » incompatible avec le type « {type_id} » : ignoré")
            genre_id, genre_conf = None, 0.0

        confidences = {
            "title": title.confidence if title else 0.0,
            "authors": authors.confidence if authors else 0.0,
            "type": btype.confidence if btype else 0.0,
            "genre": genre_conf,
            "series": series.confidence if series else 0.0,
            "series_number": number.confidence if number else 0.0,
            "language": language.confidence if language else 0.0,
        }
        for name, d in (("Titre", title), ("Auteur", authors), ("Type", btype), ("Série", series)):
            if (
                d is not None
                and d.conflict_strength >= 0.3
                and d.confidence < self.config.confidence.automatic
            ):
                warnings.append(
                    f"{name} : sources en désaccord ({', '.join(d.agreeing)} vs {', '.join(d.conflicting)})"
                )

        cls = Classification(
            title=title.value if title else None,
            subtitle=(llm or {}).get("subtitle") or extra.get("subtitle"),
            original_title=(llm or {}).get("original_title"),
            authors=list(authors.value) if authors else [],
            language=language.value if language else None,
            book_type=type_id,
            genre=genre_id,
            subgenres=list((llm or {}).get("subgenres") or []),
            topics=list((llm or {}).get("topics") or []),
            series=series.value if series else None,
            series_number=float(number.value) if number else None,
            isbn=isbn.value if isbn else None,
            confidences=confidences,
            analysis_level=level if llm is not None else 0,
            llm_used=llm is not None,
            model=self.provider.model_id if (llm is not None and self.provider) else None,
            sources={k: d.source for k, d in (("title", title), ("authors", authors), ("type", btype),
                                              ("genre", genre), ("series", series)) if d is not None},
            warnings=warnings,
        )  # fmt: skip
        if cls.series is None and number is not None and number.source != "epub":
            cls.series_number = None  # a lone number without series is meaningless
            cls.confidences["series_number"] = 0.0
        cls.confidence = self.final_confidence(cls)
        cls.reason = (llm or {}).get("reason") or self._heuristic_reason(cls, extra)
        return cls

    def final_confidence(self, cls: Classification) -> float:
        org = self.config.organization
        weights = {"title": 1.0, "authors": 1.0 if org.group_by_author else 0.6, "type": 1.0}
        if org.group_by_genre and self.taxonomy.has_genres(cls.book_type):
            weights["genre"] = 1.0
        c = dict(cls.confidences)
        if cls.book_type == "unknown":
            c["type"] = 0.0
        return combine_final(c, weights)

    @staticmethod
    def _heuristic_reason(cls: Classification, extra: dict) -> str:
        bits = ["Classement déterministe (métadonnées du fichier et nom de fichier)"]
        if extra.get("subject_hits"):
            bits.append("sujets : " + ", ".join(extra["subject_hits"][:3]))
        return " — ".join(bits)

    # ------------------------------------------------------------------ user edits
    def apply_overrides(self, cls: Classification, overrides: dict[str, Any] | None) -> Classification:
        if not overrides:
            return cls
        new = Classification.from_dict(cls.to_dict())
        for key in OVERRIDABLE:
            if key not in overrides:
                continue
            value = overrides[key]
            if key == "authors":
                value = normalize_author_list(value if isinstance(value, list) else [value]) if value else []
            if key == "series_number" and value not in (None, ""):
                value = float(value)
            if value == "":
                value = None
            setattr(new, key, value)
            conf_key = "type" if key == "book_type" else key
            new.confidences[conf_key] = 1.0
        if "book_type" in overrides and "genre" not in overrides:
            if new.genre and self.taxonomy.genre_type(new.genre) != new.book_type:
                new.genre = None
        if "genre" in overrides and new.genre and "book_type" not in overrides:
            new.book_type = self.taxonomy.genre_type(new.genre) or new.book_type
            new.confidences["type"] = 1.0
        if "series" in overrides and not new.series:
            new.series_number = None
        new.user_edited = True
        new.confidence = self.final_confidence(new)
        new.reason = "Modifié manuellement — " + (cls.reason or "")
        return new


def describe_decision(d: FieldDecision | None) -> str:  # pragma: no cover - debugging helper
    if d is None:
        return "-"
    return f"{d.value!r} ({d.confidence:.2f}, {d.source}; +{d.agreeing} -{d.conflicting})"
