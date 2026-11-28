"""Synthetic EPUB generator (tests, demo library). Produces small but valid EPUB 2/3 files."""

from __future__ import annotations

import struct
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape


def tiny_png(rgb: tuple[int, int, int] = (40, 90, 160), w: int = 60, h: int = 90) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


LOREM_FR = (
    "Le vent soufflait sur la plaine et les voyageurs avançaient lentement vers la montagne. "
    "Il savait que la route serait longue, mais elle ne voulait pas renoncer. "
    "Dans le silence de la nuit, ils parlaient de ce qui les attendait au-delà des collines. "
)
LOREM_EN = (
    "The wind was blowing across the plain and the travellers walked slowly towards the mountain. "
    "He knew that the road would be long, but she did not want to give up. "
    "In the silence of the night they talked about what was waiting for them beyond the hills. "
)


@dataclass
class EpubSpec:
    title: str | None = "Livre de test"
    authors: list[str] = field(default_factory=lambda: ["Auteur Test"])
    language: str | None = "fr"
    isbn: str | None = None
    identifier: str = "urn:uuid:00000000-0000-4000-8000-000000000000"
    subjects: list[str] = field(default_factory=list)
    description: str | None = None
    publisher: str | None = None
    date: str | None = None
    series: str | None = None
    series_index: float | None = None
    epub3: bool = True
    cover: bool = True
    chapters: list[tuple[str, str]] | None = None
    chapter_count: int = 5
    chapter_paragraphs: int = 12
    body_text: str | None = None  # paragraph repeated in chapters (defaults to lorem in language)
    no_metadata: bool = False
    corrupt: str | None = None  # "zip" | "no_container" | "bad_opf" | "entities" | "truncated"


def _chapters(spec: EpubSpec) -> list[tuple[str, str]]:
    if spec.chapters is not None:
        return spec.chapters
    para = spec.body_text or (LOREM_EN if (spec.language or "").startswith("en") else LOREM_FR)
    label = "Chapter" if (spec.language or "").startswith("en") else "Chapitre"
    return [
        (f"{label} {i}", "\n".join([para] * spec.chapter_paragraphs))
        for i in range(1, spec.chapter_count + 1)
    ]


def _xhtml(title: str, body: str) -> str:
    paras = "".join(f"<p>{escape(p)}</p>" for p in body.split("\n") if p.strip())
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
        f"<head><title>{escape(title)}</title><style>p{{margin:0}}</style></head>"
        f"<body><h1>{escape(title)}</h1>{paras}</body></html>"
    )


def make_epub(path: str | Path, spec: EpubSpec | None = None, **kwargs: object) -> Path:
    spec = spec or EpubSpec()
    for k, v in kwargs.items():
        setattr(spec, k, v)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if spec.corrupt == "zip":
        path.write_bytes(b"PK\x03\x04 this is not really a zip archive" * 10)
        return path

    chapters = _chapters(spec)
    md: list[str] = []
    if not spec.no_metadata:
        md.append(f'<dc:identifier id="bookid">{escape(spec.identifier)}</dc:identifier>')
        if spec.isbn:
            md.append(f'<dc:identifier opf:scheme="ISBN">{escape(spec.isbn)}</dc:identifier>')
        if spec.title:
            md.append(f"<dc:title>{escape(spec.title)}</dc:title>")
        for i, a in enumerate(spec.authors):
            if spec.epub3:
                md.append(f'<dc:creator id="cre{i}">{escape(a)}</dc:creator>')
                md.append(f'<meta refines="#cre{i}" property="role" scheme="marc:relators">aut</meta>')
            else:
                md.append(f'<dc:creator opf:role="aut">{escape(a)}</dc:creator>')
        if spec.language:
            md.append(f"<dc:language>{escape(spec.language)}</dc:language>")
        for s in spec.subjects:
            md.append(f"<dc:subject>{escape(s)}</dc:subject>")
        if spec.description:
            md.append(f"<dc:description>{escape(spec.description)}</dc:description>")
        if spec.publisher:
            md.append(f"<dc:publisher>{escape(spec.publisher)}</dc:publisher>")
        if spec.date:
            md.append(f"<dc:date>{escape(spec.date)}</dc:date>")
        if spec.series:
            md.append(f'<meta name="calibre:series" content="{escape(spec.series)}"/>')
            if spec.series_index is not None:
                md.append(f'<meta name="calibre:series_index" content="{spec.series_index}"/>')
        if spec.cover:
            md.append('<meta name="cover" content="cover-img"/>')
        if spec.epub3:
            md.append('<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>')

    manifest = ['<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>']
    if spec.epub3:
        manifest.append(
            '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        )
    if spec.cover:
        props = ' properties="cover-image"' if spec.epub3 else ""
        manifest.append(f'<item id="cover-img" href="images/cover.png" media-type="image/png"{props}/>')
    manifest.append('<item id="titlepage" href="text/titlepage.xhtml" media-type="application/xhtml+xml"/>')
    spine = ['<itemref idref="titlepage"/>']
    for i in range(len(chapters)):
        manifest.append(
            f'<item id="ch{i + 1}" href="text/ch{i + 1:03d}.xhtml" media-type="application/xhtml+xml"/>'
        )
        spine.append(f'<itemref idref="ch{i + 1}"/>')

    version = "3.0" if spec.epub3 else "2.0"
    entity = ""
    if spec.corrupt == "entities":
        entity = '<!DOCTYPE package [<!ENTITY xxe SYSTEM "file:///etc/passwd"><!ENTITY big "AAAAAAAAAA">]>'
        md.append("<dc:subject>&xxe;&big;</dc:subject>")
    opf = (
        '<?xml version="1.0" encoding="utf-8"?>'
        + entity
        + f'<package xmlns="http://www.idpf.org/2007/opf" version="{version}" unique-identifier="bookid">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">'
        + "".join(md)
        + "</metadata><manifest>"
        + "".join(manifest)
        + '</manifest><spine toc="ncx">'
        + "".join(spine)
        + "</spine></package>"
    )
    if spec.corrupt == "bad_opf":
        opf = opf[: len(opf) // 2]
    navpoints = "".join(
        f'<navPoint id="n{i}" playOrder="{i}"><navLabel><text>{escape(t)}</text></navLabel>'
        f'<content src="text/ch{i:03d}.xhtml"/></navPoint>'
        for i, (t, _) in enumerate(chapters, 1)
    )
    ncx = (
        '<?xml version="1.0" encoding="utf-8"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
        f"<head/><docTitle><text>{escape(spec.title or '')}</text></docTitle><navMap>{navpoints}</navMap></ncx>"
    )
    nav = (
        '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops"><head><title>TOC</title></head><body>'
        '<nav epub:type="toc"><ol>'
        + "".join(
            f'<li><a href="text/ch{i:03d}.xhtml">{escape(t)}</a></li>' for i, (t, _) in enumerate(chapters, 1)
        )
        + "</ol></nav></body></html>"
    )
    title_page = _xhtml(
        spec.title or "", " ".join(spec.authors) + ("\nISBN " + spec.isbn if spec.isbn else "")
    )

    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        if spec.corrupt != "no_container":
            z.writestr(
                "META-INF/container.xml",
                '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                "</rootfiles></container>",
                compress_type=zipfile.ZIP_DEFLATED,
            )
        z.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/toc.ncx", ncx, compress_type=zipfile.ZIP_DEFLATED)
        if spec.epub3:
            z.writestr("OEBPS/nav.xhtml", nav, compress_type=zipfile.ZIP_DEFLATED)
        if spec.cover:
            z.writestr("OEBPS/images/cover.png", tiny_png(), compress_type=zipfile.ZIP_STORED)
        z.writestr("OEBPS/text/titlepage.xhtml", title_page, compress_type=zipfile.ZIP_DEFLATED)
        for i, (t, body) in enumerate(chapters, 1):
            z.writestr(f"OEBPS/text/ch{i:03d}.xhtml", _xhtml(t, body), compress_type=zipfile.ZIP_DEFLATED)
    if spec.corrupt == "truncated":
        data = path.read_bytes()
        path.write_bytes(data[: len(data) // 3])
    return path
