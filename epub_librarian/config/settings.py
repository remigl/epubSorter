"""User configuration (YAML). Every rule is editable from the GUI and from this file."""

from __future__ import annotations

import dataclasses
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from epub_librarian.core.logging_setup import get_logger
from epub_librarian.core.paths import default_config_path

log = get_logger("config")


CONFIG_VERSION = 3


@dataclass
class LibrarySettings:
    source_directory: str = ""
    destination_directory: str = ""
    formats: list[str] = field(default_factory=lambda: ["epub", "pdf"])  # analysed formats


@dataclass
class OrganizationSettings:
    # Default tree: Genre / Auteur / fichier ("Science-Fiction/Asimov, Isaac/...").
    max_depth: int = 2
    group_by_type: bool = False  # adds a first level "Fiction" / "Non-Fiction"
    group_by_genre: bool = True
    group_by_author: bool = True
    group_by_series: bool = False  # a folder per series (needs max_depth large enough)
    # One folder per person whatever the spelling (Dostoïevski / Dostoevsky / Dostojewski...)
    unify_authors: bool = True
    # The volumes of one series (or same title + author) share the same genre folder
    keep_volumes_together: bool = True
    # A book whose genre disagrees with almost all the other books of its author is aligned
    author_genre_consistency: bool = True
    # "simple": ~15 folders (Imaginaire, Policier & Thriller, Histoire & Société...) · "detailed": ~30
    genre_folders: str = "simple"
    # Adaptive taxonomy: a genre folder that would hold fewer books than this is merged into
    # the type's "misc" folder, to avoid nearly empty folders. 1 = disabled (default: the
    # controlled taxonomy already bounds the number of folders, and folders stay stable).
    min_books_per_genre: int = 1
    mode: str = "move"  # "move" | "copy"
    unsorted_folder: str = "A Trier"
    duplicates_folder: str = "Doublons"
    unknown_author: str = "Auteur inconnu"


@dataclass
class NamingSettings:
    # File name = title only (the author is already the folder). Tokens: {title} {author}
    # {series} {series_number} {subtitle} {language} — e.g. "{series_number} - {title}".
    template: str = "{title}"
    series_template: str = "{title}"
    # used when the file already sits in a series folder (needs max_depth large enough)
    series_folder_template: str = "{title}"
    # "first_last": "Fiodor Dostoïevski" · "last_first": "Dostoïevski, Fiodor"
    author_format: str = "first_last"
    number_padding: int = 2
    max_authors: int = 2
    authors_separator: str = " & "
    max_filename_length: int = 150
    max_path_length: int = 240  # Windows MAX_PATH safety margin; 0 = unlimited


@dataclass
class ConfidenceSettings:
    automatic: float = 0.90
    review: float = 0.70
    series: float = 0.70  # below: the series is not used for folders / names
    series_number: float = 0.80  # below: the volume number is not used in names
    preselect_high: bool = True
    preselect_review: bool = False
    preselect_low: bool = False


@dataclass
class AnalysisSettings:
    level2_enabled: bool = True
    level3_enabled: bool = True
    sample_chars: int = 6000
    level3_chunk_chars: int = 4000
    level3_max_chunks: int = 6
    skip_llm_when_metadata_sufficient: bool = True
    llm_trust: float = 0.95  # LLMs tend to be over-confident: their self-reported scores are scaled
    workers: int = 0  # extraction / hashing threads, 0 = automatic


@dataclass
class LLMSettings:
    provider: str = "ollama"  # "ollama" | "llamacpp" | "lmstudio" | "none"
    base_url: str = ""  # empty = provider default (always localhost)
    model: str = ""
    temperature: float = 0.1
    context: int = 0  # 0 = automatic
    timeout: float = 180.0
    concurrency: int = 1
    max_retries: int = 1
    # "schema": strict JSON schema (best) · "json": any JSON object · "off": free text, repaired afterwards.
    structured_output: str = "schema"
    allow_lan: bool = False  # allow a server on the local network (192.168.x.x...). Internet: never.


@dataclass
class DuplicateSettings:
    detect_probable: bool = True
    title_similarity: float = 0.92
    use_original_title: bool = True


@dataclass
class MetadataSettings:
    # Write the corrected metadata (title, authors, series, language, genre, ISBN) into the
    # files that are organised. Reversible: the undo restores the original metadata.
    write_on_apply: bool = True
    add_genre_subject: bool = True  # adds the genre (e.g. "Science-Fiction") to the subjects / keywords


@dataclass
class SafetySettings:
    never_delete: bool = True  # enforced: cannot be disabled
    require_confirmation: bool = True
    create_backup_log: bool = True
    verify_hash_after_move: bool = True


@dataclass
class UISettings:
    theme: str = "dark"  # "dark" | "light"


@dataclass
class DatabaseSettings:
    path: str = ""  # empty = per-user application directory


@dataclass
class SearchSettings:
    enabled: bool = False
    embedding_model: str = "nomic-embed-text"


@dataclass
class AppConfig:
    library: LibrarySettings = field(default_factory=LibrarySettings)
    organization: OrganizationSettings = field(default_factory=OrganizationSettings)
    naming: NamingSettings = field(default_factory=NamingSettings)
    confidence: ConfidenceSettings = field(default_factory=ConfidenceSettings)
    analysis: AnalysisSettings = field(default_factory=AnalysisSettings)
    llm: LLMSettings = field(default_factory=LLMSettings)
    duplicates: DuplicateSettings = field(default_factory=DuplicateSettings)
    metadata: MetadataSettings = field(default_factory=MetadataSettings)
    safety: SafetySettings = field(default_factory=SafetySettings)
    ui: UISettings = field(default_factory=UISettings)
    database: DatabaseSettings = field(default_factory=DatabaseSettings)
    search: SearchSettings = field(default_factory=SearchSettings)
    taxonomy: dict[str, Any] = field(default_factory=dict)  # overrides of the default taxonomy
    config_version: int = CONFIG_VERSION

    # ------------------------------------------------------------------ helpers
    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "AppConfig":
        cfg = cls()
        data = data or {}
        _merge_into(cfg, data)
        if int(data.get("config_version", 1) or 1) < 2:
            # v1 files were written with the old default tree Type / Genre / Auteur / Série:
            # switch to Genre / Auteur unless the user had customised the tree.
            o = cfg.organization
            if o.group_by_type and o.max_depth == 3:
                o.group_by_type, o.group_by_series, o.max_depth = False, False, 2
        version = int(data.get("config_version", 1) or 1)
        if version < 3:
            # v1/v2 default names were "Author - Series - 01 - Title": now title only, "First Last".
            n = cfg.naming
            if n.template == "{author} - {title}":
                n.template = "{title}"
            if n.series_template == "{author} - {series} - {series_number} - {title}":
                n.series_template = "{title}"
            if n.series_folder_template == "{series_number} - {title}":
                n.series_folder_template = "{title}"
        cfg.config_version = CONFIG_VERSION
        cfg.validate()
        return cfg

    def copy(self) -> "AppConfig":
        return AppConfig.from_dict(self.to_dict())

    def validate(self) -> None:
        c = self.confidence
        c.automatic = _clamp(c.automatic, 0.0, 1.0)
        c.review = _clamp(c.review, 0.0, 1.0)
        if c.review > c.automatic:
            c.review = c.automatic
        c.series_number = _clamp(c.series_number, 0.0, 1.0)
        c.series = _clamp(c.series, 0.0, 1.0)
        o = self.organization
        o.max_depth = max(1, min(int(o.max_depth), 6))
        o.min_books_per_genre = max(1, int(o.min_books_per_genre))
        if o.genre_folders not in ("simple", "detailed"):
            o.genre_folders = "simple"
        if o.mode not in ("move", "copy"):
            o.mode = "move"
        n = self.naming
        n.number_padding = max(1, min(int(n.number_padding), 4))
        n.max_filename_length = max(40, min(int(n.max_filename_length), 240))
        n.max_path_length = max(0, int(n.max_path_length))
        n.max_authors = max(1, int(n.max_authors))
        if n.author_format not in ("first_last", "last_first"):
            n.author_format = "first_last"
        self.llm.temperature = _clamp(self.llm.temperature, 0.0, 2.0)
        self.llm.concurrency = max(1, min(int(self.llm.concurrency), 16))
        self.llm.max_retries = max(0, min(int(self.llm.max_retries), 5))
        fmts = self.library.formats
        if isinstance(fmts, str):
            fmts = [f.strip().lower() for f in fmts.split(",")]
        self.library.formats = [f for f in (fmts or []) if f in ("epub", "pdf")] or ["epub", "pdf"]
        if self.llm.structured_output not in ("schema", "json", "off"):
            self.llm.structured_output = "schema"
        self.analysis.llm_trust = _clamp(self.analysis.llm_trust, 0.1, 1.0)
        # Non negotiable safety rule.
        self.safety.never_delete = True


def _clamp(v: Any, lo: float, hi: float) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return lo
    return max(lo, min(hi, v))


def _merge_into(obj: Any, data: dict[str, Any]) -> None:
    for key, value in data.items():
        if not hasattr(obj, key):
            log.warning("Unknown configuration key ignored: %s", key)
            continue
        current = getattr(obj, key)
        if dataclasses.is_dataclass(current) and isinstance(value, dict):
            _merge_into(current, value)
        elif isinstance(current, bool):
            setattr(obj, key, bool(value))
        elif isinstance(current, int) and not isinstance(current, bool):
            try:
                setattr(obj, key, int(value))
            except (TypeError, ValueError):
                log.warning("Invalid integer for %s: %r", key, value)
        elif isinstance(current, float):
            try:
                setattr(obj, key, float(value))
            except (TypeError, ValueError):
                log.warning("Invalid number for %s: %r", key, value)
        elif isinstance(current, str):
            setattr(obj, key, "" if value is None else str(value))
        else:
            setattr(obj, key, value)


def load_config(path: str | os.PathLike | None = None) -> AppConfig:
    p = Path(path) if path else default_config_path()
    if not p.exists():
        return AppConfig()
    try:
        with open(p, encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        if not isinstance(data, dict):
            raise ValueError("root must be a mapping")
        return AppConfig.from_dict(data)
    except Exception as exc:  # a broken config must never prevent the app from starting
        log.error("Invalid configuration %s (%s): defaults are used", p, exc)
        return AppConfig()


def save_config(cfg: AppConfig, path: str | os.PathLike | None = None) -> Path:
    p = Path(path) if path else default_config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    cfg.validate()
    text = yaml.safe_dump(cfg.to_dict(), allow_unicode=True, sort_keys=False)
    # atomic write: never leave a half written config
    fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".yaml", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return p
