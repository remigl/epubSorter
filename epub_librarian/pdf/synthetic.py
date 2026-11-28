"""Synthetic PDF generator (tests, demo): small valid PDFs with metadata and real text."""

from __future__ import annotations

import textwrap
from pathlib import Path

from epub_librarian.epub.synthetic import LOREM_EN, LOREM_FR


def _hex(s: str) -> bytes:
    return b"<FEFF" + s.encode("utf-16-be").hex().upper().encode() + b">"


def _text_line(s: str) -> bytes:
    raw = s.encode("cp1252", "replace")
    return b"(" + raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b") Tj T*\n"


def make_pdf(
    path: str | Path,
    title: str | None = "Document de test",
    author: str | None = "Auteur Test",
    subject: str | None = None,
    keywords: str | None = None,
    pages: list[str] | None = None,
    page_count: int = 6,
    language: str = "fr",
    scanned: bool = False,
    isbn: str | None = None,
    corrupt: bool = False,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if corrupt:
        path.write_bytes(b"%PDF-1.4\n%garbage without objects nor xref\n" * 5)
        return path
    if pages is None:
        para = LOREM_EN if language.startswith("en") else LOREM_FR
        pages = [(title or "") + "\n" + (author or "") + (f"\nISBN {isbn}" if isbn else "")]
        pages += [f"Chapitre {i}\n" + para * 8 for i in range(1, page_count)]

    objects: list[bytes] = []

    def add(obj: bytes) -> int:
        objects.append(obj)
        return len(objects)

    catalog = add(b"")  # placeholder, filled below
    pages_id = add(b"")
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    kids = []
    for text in pages:
        if scanned:
            stream = b"0.85 g 40 40 515 762 re f 0 g 60 700 200 80 re f"
        else:
            body = b"BT /F1 10 Tf 13 TL 50 790 Td\n"
            for para in text.split("\n"):
                for line in textwrap.wrap(para, 95) or [""]:
                    body += _text_line(line)
            stream = body + b"ET"
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        kids.append(
            add(
                b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 %d 0 R >> >> "
                b"/Contents %d 0 R >>" % (pages_id, font, content)
            )
        )
    objects[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R /Lang (%s) >>" % (pages_id, language.encode())
    objects[pages_id - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
        b" ".join(b"%d 0 R" % k for k in kids),
        len(kids),
    )
    info_parts = []
    for key, val in (("Title", title), ("Author", author), ("Subject", subject), ("Keywords", keywords)):
        if val:
            info_parts.append(b"/" + key.encode() + b" " + _hex(val))
    info_parts.append(b"/Producer (EPUB Librarian synthetic) /CreationDate (D:20190101000000Z)")
    info = add(b"<< " + b" ".join(info_parts) + b" >>")

    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        catalog,
        info,
        xref,
    )
    path.write_bytes(bytes(out))
    return path
