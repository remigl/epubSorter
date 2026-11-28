"""Domain models shared by every layer (pure data, no I/O)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class ConfidenceLevel(str, Enum):
    HIGH = "high"  # >= automatic threshold: may be pre-validated
    REVIEW = "review"  # between review and automatic thresholds: must be checked
    LOW = "low"  # < review threshold: goes to "A Trier", never moved automatically

    @classmethod
    def from_score(cls, score: float, automatic: float, review: float) -> "ConfidenceLevel":
        if score >= automatic:
            return cls.HIGH
        if score >= review:
            return cls.REVIEW
        return cls.LOW


@dataclass
class EpubMetadata:
    """Everything that can be read from a book file (EPUB or PDF) without an LLM."""

    format: str = "epub"  # "epub" | "pdf"
    title: str | None = None
    subtitle: str | None = None
    authors: list[str] = field(default_factory=list)
    contributors: list[str] = field(default_factory=list)
    publisher: str | None = None
    date: str | None = None
    isbn: str | None = None
    identifiers: list[str] = field(default_factory=list)
    language: str | None = None
    description: str | None = None
    subjects: list[str] = field(default_factory=list)
    series: str | None = None
    series_index: float | None = None
    epub_version: str | None = None
    opf_path: str | None = None
    cover_href: str | None = None
    toc: list[str] = field(default_factory=list)
    chapter_count: int = 0
    spine_count: int = 0
    page_count: int = 0  # PDF only
    has_text: bool | None = None  # PDF only: False for scanned documents
    warnings: list[str] = field(default_factory=list)

    @property
    def has_cover(self) -> bool:
        return bool(self.cover_href)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "EpubMetadata":
        data = dict(data or {})
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class BookFile:
    """A file on disk plus what was extracted from it."""

    path: str
    sha256: str
    size: int
    mtime_ns: int
    metadata: EpubMetadata | None = None
    error: str | None = None

    @property
    def filename(self) -> str:
        import os

        return os.path.basename(self.path)

    @property
    def extension(self) -> str:
        import os

        return os.path.splitext(self.path)[1].lower()

    @property
    def format(self) -> str:
        return self.extension.lstrip(".")

    @property
    def is_valid(self) -> bool:
        return self.error is None and self.metadata is not None


BOOK_TYPES = [
    "fiction",
    "nonfiction",
    "reference",
    "textbook",
    "comics",
    "manga",
    "poetry",
    "theatre",
    "other",
    "unknown",
]


@dataclass
class Classification:
    """Final, fused decision for one book (one sha256)."""

    title: str | None = None
    subtitle: str | None = None
    original_title: str | None = None
    authors: list[str] = field(default_factory=list)  # canonical "Last, First"
    language: str | None = None
    book_type: str = "unknown"
    genre: str | None = None  # taxonomy id (e.g. "fantasy", "history")
    subgenres: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)
    series: str | None = None
    series_number: float | None = None
    isbn: str | None = None
    confidences: dict[str, float] = field(default_factory=dict)
    confidence: float = 0.0
    analysis_level: int = 0  # 0 = heuristics only, 1 = metadata, 2 = samples, 3 = full text
    llm_used: bool = False
    model: str | None = None
    reason: str = ""
    sources: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    user_edited: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Classification":
        data = dict(data or {})
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


class ProposalAction(str, Enum):
    MOVE = "move"  # organise into the library
    DUPLICATE = "duplicate"  # move into the duplicates folder (never deleted)
    UNSORTED = "unsorted"  # move into "A Trier"
    NONE = "none"  # already at the right place
    SKIP = "skip"  # do nothing (error, ignored by the user...)


@dataclass
class Proposal:
    """What the planner proposes for one file. Nothing is touched until applied."""

    source_path: str
    sha256: str
    action: ProposalAction
    destination_path: str | None
    folder_parts: list[str]
    filename: str | None
    level: ConfidenceLevel
    confidence: float
    selected: bool
    classification: Classification | None = None
    duplicate_group: int | None = None
    notes: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def will_change(self) -> bool:
        return self.action in (ProposalAction.MOVE, ProposalAction.DUPLICATE, ProposalAction.UNSORTED)


@dataclass
class DuplicateGroup:
    group_id: int
    kind: str  # "exact" | "isbn" | "title" | "semantic"
    confidence: float
    paths: list[str]
    best_path: str
    reason: str = ""
    resolution: str = "default"  # "default" | "keep_all" | "keep_best" | "ignore"


@dataclass
class OperationRecord:
    id: int | None
    batch_id: int
    op: str  # "move" | "copy" | "mkdir"
    src: str
    dst: str
    sha256: str | None
    size: int | None
    status: str  # "pending" | "done" | "failed" | "undone"
    error: str | None = None
    created_at: str | None = None


@dataclass
class ApplyResult:
    batch_id: int | None
    done: int = 0
    failed: int = 0
    skipped: int = 0
    metadata_written: int = 0
    metadata_failed: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class UndoResult:
    batch_id: int | None
    restored: int = 0
    failed: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)
