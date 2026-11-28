"""Representative excerpts for analysis levels 2 and 3, without loading whole books for nothing."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from epub_librarian.core.errors import EpubError
from epub_librarian.epub.reader import EpubReader, ManifestItem, find_isbn_in_text

_FRONT_MATTER = re.compile(
    r"cover|couv|title|titre|copyright|toc|nav|contents|sommaire|table|dedica|ded[ie]|colophon|"
    r"legal|mentions|front|about|acknow|remerc|isbn|imprint|halftitle|pagetitre|garde",
    re.I,
)
_MIN_CHAPTER_CHARS = 1200


@dataclass
class Samples:
    toc: list[str] = field(default_factory=list)
    beginning: str = ""
    passages: list[str] = field(default_factory=list)
    chapter_starts: list[str] = field(default_factory=list)
    isbn: str | None = None
    total_chars_estimate: int = 0

    def total_chars(self) -> int:
        return len(self.beginning) + sum(map(len, self.passages)) + sum(map(len, self.chapter_starts))


def _cut(text: str, n: int, start: int = 0) -> str:
    if n <= 0 or not text:
        return ""
    chunk = text[start : start + n]
    if start > 0:  # start on a word boundary
        sp = chunk.find(" ")
        if 0 <= sp < 40:
            chunk = chunk[sp + 1 :]
    if len(chunk) == n:
        cut = chunk.rfind(" ")
        if cut > n * 0.7:
            chunk = chunk[:cut]
        chunk += " […]"
    return chunk.strip()


def _is_front(item: ManifestItem) -> bool:
    return bool(_FRONT_MATTER.search(item.href.rsplit("/", 1)[-1]))


def build_samples(path: str, budget_chars: int = 6000) -> Samples:
    """Beginning of the first real chapter + passages at ~25/50/75 % + starts of a few chapters."""
    out = Samples()
    try:
        with EpubReader(path) as r:
            try:
                out.toc = r.read_toc()[:60]
            except EpubError:
                out.toc = []
            items = [
                i for i in r.spine_items()
                if "html" in i.media_type or i.href.lower().endswith((".xhtml", ".html", ".htm"))
            ]  # fmt: skip
            if not items:
                return out
            sizes = [max(r.member_size(i.href), 1) for i in items]
            total = sum(sizes)
            out.total_chars_estimate = total // 2

            # ISBN often sits on the copyright page, in the first documents.
            for it in items[:4] + items[-3:]:
                txt = r.document_text(it)
                isbn = find_isbn_in_text(txt) if txt else None
                if isbn:
                    out.isbn = isbn
                    break

            cache: dict[str, str] = {}

            def text_of(it: ManifestItem) -> str:
                if it.href not in cache:
                    cache[it.href] = r.document_text(it)
                return cache[it.href]

            first_idx = 0
            for idx, it in enumerate(items):
                if not _is_front(it) and len(text_of(it)) >= _MIN_CHAPTER_CHARS:
                    first_idx = idx
                    break
            else:
                first_idx = max(range(len(items)), key=lambda k: sizes[k])

            b_begin = int(budget_chars * 0.4)
            b_pass = int(budget_chars * 0.4)
            b_chap = budget_chars - b_begin - b_pass

            out.beginning = _cut(text_of(items[first_idx]), b_begin)

            # Passages at 25 / 50 / 75 % of the book (by compressed size, no full decode).
            per = b_pass // 3
            cumulative = 0
            targets = [total * f for f in (0.25, 0.5, 0.75)]
            chosen: list[int] = []
            for idx, s in enumerate(sizes):
                cumulative += s
                while targets and cumulative >= targets[0]:
                    targets.pop(0)
                    if idx != first_idx and idx not in chosen:
                        chosen.append(idx)
            for idx in chosen:
                txt = text_of(items[idx])
                out.passages.append(_cut(txt, per, start=max(0, len(txt) // 2 - per // 2)))

            # Starts of a few other chapters.
            others = [
                i for i in range(first_idx + 1, len(items)) if i not in chosen and not _is_front(items[i])
            ]
            if others:
                step = max(1, len(others) // 4)
                picks = others[::step][:4]
                per_c = max(150, b_chap // max(1, len(picks)))
                for idx in picks:
                    txt = text_of(items[idx])
                    if txt:
                        out.chapter_starts.append(_cut(txt, per_c))
    except EpubError:
        return out
    out.passages = [p for p in out.passages if p]
    return out


def full_text_chunks(
    path: str, chunk_chars: int = 4000, max_chunks: int = 6, max_total: int = 3_000_000
) -> list[str]:
    """Level 3: the whole text, split into chunks, keeping ``max_chunks`` evenly spread chunks."""
    parts: list[str] = []
    size = 0
    try:
        with EpubReader(path) as r:
            for _, txt in r.iter_texts():
                if txt:
                    parts.append(txt)
                    size += len(txt)
                    if size >= max_total:
                        break
    except EpubError:
        return []
    text = "\n".join(parts)
    if not text:
        return []
    chunks = [text[i : i + chunk_chars] for i in range(0, len(text), chunk_chars)]
    if len(chunks) <= max_chunks:
        return chunks
    step = (len(chunks) - 1) / (max_chunks - 1) if max_chunks > 1 else 0
    return [chunks[round(k * step)] for k in range(max_chunks)]
