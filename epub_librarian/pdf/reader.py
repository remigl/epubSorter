"""Safe PDF reader (read-only, via pypdf).

PDF metadata are much less reliable than EPUB metadata ("Microsoft Word - doc1.doc",
author "Administrator"...), so the reader also extracts a little text from the first pages
(ISBN, language) and the classifier trusts PDF metadata less. Scanned PDFs (images only)
have no text: they are classified from their metadata / file name, or end up in "A Trier".
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any, Iterator

from epub_librarian.core.errors import EpubError
from epub_librarian.core.models import EpubMetadata
from epub_librarian.core.text import collapse_ws
from epub_librarian.epub.samples import Samples, _cut
from epub_librarian.metadata.isbn import find_isbn
from epub_librarian.metadata.language import detect_language, normalize_language

MAX_PAGE_CHARS = 30_000
MAX_TOC_ENTRIES = 400
SCAN_PAGES = 6  # pages read during the scan (ISBN, language, "has text?")
_MIN_TEXT = 60

# pypdf is chatty about broken files: keep its warnings out of the user's journal.
logging.getLogger("pypdf").setLevel(logging.ERROR)


def _open(path: str) -> Any:
    try:
        from pypdf import PasswordType, PdfReader
    except ImportError as e:  # pragma: no cover - dependency missing
        raise EpubError("Lecture des PDF indisponible (module pypdf absent)") from e
    try:
        reader = PdfReader(path, strict=False)
    except Exception as e:  # pypdf raises many different errors on hostile files
        raise EpubError(f"PDF illisible : {e}") from e
    if reader.is_encrypted:
        try:
            result = reader.decrypt("")  # many PDFs only have an owner password
        except Exception as e:
            raise EpubError(f"PDF chiffré : déchiffrement impossible ({e})") from e
        if result == PasswordType.NOT_DECRYPTED:
            raise EpubError("PDF protégé par un mot de passe")
    return reader


def _page_count(reader: Any) -> int:
    try:
        return len(reader.pages)
    except Exception as e:
        raise EpubError(f"Arborescence de pages illisible : {e}") from e


def _page_text(reader: Any, index: int) -> str:
    try:
        txt = reader.pages[index].extract_text() or ""
    except Exception:
        return ""
    lines = (collapse_ws(line) for line in txt[:MAX_PAGE_CHARS].splitlines())
    return "\n".join(line for line in lines if line)


def _s(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict):  # XMP language alternatives {"x-default": "..."}
        value = next(iter(value.values()), None)
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    s = collapse_ws(str(value)) if value is not None else ""
    s = s.strip("\x00 ")
    return s or None


def _outline_titles(reader: Any) -> list[str]:
    out: list[str] = []

    def walk(items: Any, depth: int = 0) -> None:
        if depth > 6 or len(out) >= MAX_TOC_ENTRIES:
            return
        for it in items or []:
            if isinstance(it, list):
                walk(it, depth + 1)
            else:
                title = _s(getattr(it, "title", None))
                if title:
                    out.append(title)
            if len(out) >= MAX_TOC_ENTRIES:
                return

    try:
        walk(reader.outline)
    except Exception:
        return out
    return out


def _date(raw: Any) -> str | None:
    if isinstance(raw, datetime):
        return raw.date().isoformat()
    s = _s(raw)
    if not s:
        return None
    m = re.search(r"(1[5-9]\d\d|20\d\d)", s)
    return m.group(1) if m else None


def read_pdf_metadata(path: str) -> EpubMetadata:
    reader = _open(path)
    pages = _page_count(reader)
    meta = EpubMetadata(format="pdf", page_count=pages)
    try:
        meta.epub_version = _s(reader.pdf_header)  # "%PDF-1.7"
    except Exception:
        pass

    info: Any = None
    try:
        info = reader.metadata
    except Exception:
        meta.warnings.append("Dictionnaire d'informations illisible")
    xmp: Any = None
    try:
        xmp = reader.xmp_metadata
    except Exception:
        xmp = None

    def xmp_get(attr: str) -> Any:
        try:
            return getattr(xmp, attr) if xmp is not None else None
        except Exception:
            return None

    meta.title = _s(info.get("/Title")) if info else None
    meta.title = meta.title or _s(xmp_get("dc_title"))
    author = (_s(info.get("/Author")) if info else None) or None
    if author:
        meta.authors = [a.strip() for a in re.split(r"\s*;\s*", author) if a.strip()]
    else:
        creators = xmp_get("dc_creator") or []
        meta.authors = [c for c in (_s(x) for x in creators) if c]
    subject = _s(info.get("/Subject")) if info else None
    keywords = _s(info.get("/Keywords")) if info else None
    if subject and len(subject) > 80:
        meta.description = subject[:5000]
    elif subject:
        meta.subjects.append(subject)
    if keywords:
        meta.subjects += [k.strip() for k in re.split(r"[;,]", keywords) if k.strip()][:20]
    for s in xmp_get("dc_subject") or []:
        if _s(s) and _s(s) not in meta.subjects:
            meta.subjects.append(_s(s))  # type: ignore[arg-type]
    meta.description = meta.description or _s(xmp_get("dc_description"))
    meta.publisher = _s(xmp_get("dc_publisher"))
    meta.date = _date(info.get("/CreationDate")) if info else None
    lang = _s(xmp_get("dc_language"))
    try:
        lang = lang or _s(reader.trailer["/Root"].get("/Lang"))
    except Exception:
        pass
    meta.language = normalize_language(lang) if lang else None
    for ident in xmp_get("dc_identifier") or []:
        isbn = find_isbn(_s(ident), strict=True)
        if isbn:
            meta.isbn = isbn
            break

    meta.toc = _outline_titles(reader)
    meta.chapter_count = len(meta.toc)
    meta.spine_count = pages

    # A little text: is it a scan? ISBN on the copyright page? language?
    probe = list(range(min(SCAN_PAGES, pages))) + list(range(max(SCAN_PAGES, pages - 2), pages))
    texts = [_page_text(reader, i) for i in probe]
    joined = "\n".join(texts)
    meta.has_text = len(joined.strip()) >= _MIN_TEXT
    if not meta.has_text:
        meta.warnings.append(
            "PDF sans texte (probablement scanné) : classement sur les métadonnées et le nom"
        )
    if not meta.isbn:
        from epub_librarian.epub.reader import find_isbn_in_text

        meta.isbn = find_isbn_in_text(joined)
    if not meta.language and meta.has_text:
        code, conf = detect_language(joined)
        if code and conf >= 0.6:
            meta.language = code
    try:
        meta.cover_href = "pdf:page1" if pages and reader.pages[0].images else None
    except Exception:
        meta.cover_href = None
    return meta


def read_pdf_cover(path: str) -> bytes | None:
    """Largest JPEG / PNG image of the first page (scanned books usually start with their cover)."""
    try:
        reader = _open(path)
        if not _page_count(reader):
            return None
        best: bytes | None = None
        for img in reader.pages[0].images:
            try:
                data = img.data
            except Exception:
                continue
            if data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n":
                if best is None or len(data) > len(best):
                    best = data
        return best
    except Exception:
        return None


def _iter_text_from(reader: Any, start: int, pages: int, want: int) -> str:
    out: list[str] = []
    size = 0
    for i in range(start, pages):
        t = _page_text(reader, i)
        if t:
            out.append(t)
            size += len(t)
        if size >= want or i - start > 8:
            break
    return "\n".join(out)


def pdf_samples(path: str, budget_chars: int = 6000) -> Samples:
    out = Samples()
    try:
        reader = _open(path)
        pages = _page_count(reader)
    except EpubError:
        return out
    if not pages:
        return out
    out.toc = _outline_titles(reader)[:60]
    out.total_chars_estimate = pages * 2000
    head = [_page_text(reader, i) for i in range(min(SCAN_PAGES, pages))]
    for t in head:
        isbn = find_isbn(t) if "isbn" in t.lower() else None
        if isbn:
            out.isbn = isbn
            break
    # First "real" page: the first one with enough text after the title pages.
    first = next((i for i, t in enumerate(head) if len(t) >= 800), 0)
    b_begin, b_pass = int(budget_chars * 0.4), int(budget_chars * 0.4)
    b_chap = budget_chars - b_begin - b_pass
    out.beginning = _cut(_iter_text_from(reader, first, pages, b_begin), b_begin)
    per = b_pass // 3
    for frac in (0.25, 0.5, 0.75):
        idx = int(pages * frac)
        if idx > first:
            txt = _iter_text_from(reader, idx, pages, per)
            if txt:
                out.passages.append(_cut(txt, per))
    spots = sorted({int(pages * f) for f in (0.12, 0.4, 0.62, 0.88)} - {first})
    per_c = max(150, b_chap // max(1, len(spots)))
    for idx in spots:
        if idx < pages:
            txt = _page_text(reader, idx)
            if txt:
                out.chapter_starts.append(_cut(txt, per_c))
    return out


def pdf_text_chunks(path: str, chunk_chars: int = 4000, max_chunks: int = 6) -> list[str]:
    """Level 3: evenly spread chunks over the whole document (never decodes every page of a huge PDF)."""
    try:
        reader = _open(path)
        pages = _page_count(reader)
    except EpubError:
        return []
    if not pages:
        return []
    starts = sorted({int(pages * k / max(1, max_chunks)) for k in range(max_chunks)})
    chunks = []
    for s in starts:
        txt = _iter_text_from(reader, s, pages, chunk_chars)
        if txt:
            chunks.append(txt[:chunk_chars])
    return chunks


def iter_pages_text(path: str) -> Iterator[str]:  # pragma: no cover - utility
    reader = _open(path)
    for i in range(_page_count(reader)):
        yield _page_text(reader, i)
