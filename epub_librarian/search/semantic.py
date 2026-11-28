"""Local semantic search (V2, disabled by default).

Embeddings come from the local Ollama server (``/api/embed``), are stored in SQLite and
searched with a plain cosine similarity — no external service, no extra dependency.
"""

from __future__ import annotations

import hashlib
import math
import struct
from typing import Iterable

from epub_librarian.config.settings import AppConfig
from epub_librarian.core.events import ProgressCallback, safe_progress
from epub_librarian.core.models import BookFile, Classification
from epub_librarian.database.db import Database
from epub_librarian.llm.guard import http_json
from epub_librarian.llm.ollama import DEFAULT_URL


def _pack(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def _unpack(blob: bytes) -> list[float]:
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def book_text(b: BookFile, c: Classification | None) -> str:
    m = b.metadata
    parts = [
        c.title if c else (m.title if m else ""),
        ", ".join(c.authors) if c else "",
        " ".join([c.genre or "", *c.subgenres, *c.topics]) if c else "",
        (m.description or "") if m else "",
        " ".join(m.subjects) if m else "",
    ]
    return "\n".join(p for p in parts if p)[:4000]


class EmbeddingProvider:
    def __init__(self, model: str, base_url: str = "", allow_lan: bool = False) -> None:
        self.model = model
        self.base_url = (base_url or DEFAULT_URL).rstrip("/")
        self.allow_lan = allow_lan

    def embed(self, texts: list[str]) -> list[list[float]]:
        data = http_json(
            f"{self.base_url}/api/embed",
            {"model": self.model, "input": texts},
            timeout=120,
            allow_lan=self.allow_lan,
        )
        return data.get("embeddings") or []


class SemanticIndex:
    def __init__(self, db: Database, config: AppConfig, embedder: EmbeddingProvider | None = None) -> None:
        self.db = db
        self.model = config.search.embedding_model
        base = config.llm.base_url if config.llm.provider == "ollama" else ""
        self.embedder = embedder or EmbeddingProvider(self.model, base, config.llm.allow_lan)

    def index(self, books: Iterable[BookFile], classifications: dict[str, Classification],
              progress: ProgressCallback | None = None) -> int:  # fmt: skip
        progress = safe_progress(progress)
        todo = []
        seen = set()
        for b in books:
            if not b.is_valid or b.sha256 in seen:
                continue
            seen.add(b.sha256)
            text = book_text(b, classifications.get(b.sha256))
            th = hashlib.sha1(text.encode()).hexdigest()
            if self.db.get_embedding_hash(b.sha256, self.model) != th:
                todo.append((b.sha256, text, th))
        for i in range(0, len(todo), 16):
            chunk = todo[i : i + 16]
            vecs = self.embedder.embed([t for _, t, _ in chunk])
            for (sha, _, th), v in zip(chunk, vecs, strict=False):
                self.db.save_embedding(sha, self.model, th, _pack(v))
            progress(min(i + 16, len(todo)), len(todo), "Indexation…")
        return len(todo)

    def search(self, query: str, limit: int = 10) -> list[tuple[str, float, str]]:
        q = self.embedder.embed([query])
        if not q:
            return []
        qv = q[0]
        scored = []
        for sha, blob in self.db.all_embeddings(self.model):
            scored.append((sha, _cosine(qv, _unpack(blob))))
        scored.sort(key=lambda t: -t[1])
        out = []
        for sha, score in scored[:limit]:
            row = self.db.get_book(sha)
            out.append((sha, score, (row["title"] if row else None) or sha[:12]))
        return out
