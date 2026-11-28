"""Safe EPUB reader (EPUB 2 and 3).

Design rules:
* read-only: the EPUB is never modified;
* defensive: hostile or broken files (zip bombs, XML entities, missing container...) raise
  ``EpubError`` or degrade gracefully, they never crash the scan;
* lazy: metadata reading does not decode the book text.
"""

from __future__ import annotations

import posixpath
import re
import zipfile
from dataclasses import dataclass
from typing import Iterator
from urllib.parse import unquote

from lxml import etree
from lxml import html as lxml_html

from epub_librarian.core.errors import EpubError
from epub_librarian.core.models import EpubMetadata
from epub_librarian.core.text import collapse_ws
from epub_librarian.metadata.isbn import find_isbn

MAX_XML_BYTES = 16 * 1024 * 1024
MAX_HTML_BYTES = 32 * 1024 * 1024
MAX_IMAGE_BYTES = 32 * 1024 * 1024
MAX_TOC_ENTRIES = 400

_XML_PARSER = etree.XMLParser(
    resolve_entities=False, no_network=True, huge_tree=False, recover=True, remove_comments=True
)
_HTML_PARSER = lxml_html.HTMLParser(remove_comments=True, no_network=True, recover=True)
_IMAGE_TYPES = ("image/jpeg", "image/png", "image/gif", "image/webp", "image/svg+xml")
_BLOCK_TAGS = {
    "p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article",
    "blockquote", "pre", "dd", "dt", "header", "footer", "aside", "figcaption", "td", "th",
}  # fmt: skip


def _local(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def _iter_local(root: etree._Element, name: str) -> Iterator[etree._Element]:
    for el in root.iter():
        if _local(el.tag) == name:
            yield el


def _attr(el: etree._Element, name: str) -> str | None:
    """Attribute lookup ignoring namespaces (opf:role, role, {ns}role...)."""
    for k, v in el.attrib.items():
        if k == name or k.rsplit("}", 1)[-1] == name or k.split(":")[-1] == name:
            return v
    return None


def _text(el: etree._Element) -> str:
    return collapse_ws("".join(el.itertext()))


@dataclass
class ManifestItem:
    id: str
    href: str  # path inside the zip
    media_type: str
    properties: str


class EpubReader:
    """Usage::

    with EpubReader(path) as r:
        meta = r.read_metadata()
    """

    def __init__(self, path: str) -> None:
        self.path = path
        self._zip: zipfile.ZipFile | None = None
        self._names: dict[str, str] = {}
        self.opf_path: str | None = None
        self.opf_root: etree._Element | None = None
        self.manifest: dict[str, ManifestItem] = {}
        self.spine: list[str] = []  # manifest ids, reading order
        self.spine_toc_id: str | None = None

    # ------------------------------------------------------------------ lifecycle
    def __enter__(self) -> "EpubReader":
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def open(self) -> None:
        try:
            self._zip = zipfile.ZipFile(self.path)
        except (zipfile.BadZipFile, OSError, ValueError, EOFError) as e:
            raise EpubError(f"Fichier ZIP illisible : {e}") from e
        self._names = {}
        for n in self._zip.namelist():
            self._names.setdefault(n, n)
            self._names.setdefault(n.lower(), n)
        self._load_package()

    def close(self) -> None:
        if self._zip is not None:
            self._zip.close()
            self._zip = None

    # ------------------------------------------------------------------ raw access
    def _resolve(self, name: str) -> str | None:
        name = name.lstrip("/")
        return self._names.get(name) or self._names.get(name.lower())

    def read_member(self, name: str, limit: int = MAX_HTML_BYTES) -> bytes:
        assert self._zip is not None, "reader not opened"
        real = self._resolve(name)
        if real is None:
            raise EpubError(f"Élément absent de l'EPUB : {name}")
        info = self._zip.getinfo(real)
        if info.file_size > limit:
            raise EpubError(f"Élément trop volumineux ({info.file_size} octets) : {name}")
        try:
            with self._zip.open(info) as fh:
                data = fh.read(limit + 1)
        except (zipfile.BadZipFile, OSError, EOFError, RuntimeError, NotImplementedError, ValueError) as e:
            raise EpubError(f"Élément illisible {name} : {e}") from e
        if len(data) > limit:  # header lied about the size (zip bomb)
            raise EpubError(f"Élément trop volumineux : {name}")
        return data

    def member_size(self, name: str) -> int:
        assert self._zip is not None
        real = self._resolve(name)
        return self._zip.getinfo(real).file_size if real else 0

    def _parse_xml(self, name: str) -> etree._Element:
        data = self.read_member(name, MAX_XML_BYTES)
        try:
            root = etree.fromstring(data, _XML_PARSER)
        except etree.XMLSyntaxError as e:
            raise EpubError(f"XML invalide dans {name} : {e}") from e
        if root is None:
            raise EpubError(f"XML vide : {name}")
        return root

    # ------------------------------------------------------------------ package
    def _find_opf_path(self) -> str:
        assert self._zip is not None
        try:
            container = self._parse_xml("META-INF/container.xml")
            for rf in _iter_local(container, "rootfile"):
                full = _attr(rf, "full-path")
                if full and self._resolve(full):
                    return self._resolve(full)  # type: ignore[return-value]
        except EpubError:
            pass
        # Fallback for broken EPUBs: any .opf in the archive.
        opfs = sorted(n for n in self._zip.namelist() if n.lower().endswith(".opf"))
        if opfs:
            return opfs[0]
        raise EpubError("Aucun fichier OPF trouvé (EPUB invalide)")

    def _load_package(self) -> None:
        self.opf_path = self._find_opf_path()
        self.opf_root = self._parse_xml(self.opf_path)
        base = posixpath.dirname(self.opf_path)
        self.manifest = {}
        for item in _iter_local(self.opf_root, "item"):
            iid = _attr(item, "id")
            href = _attr(item, "href")
            if not iid or not href:
                continue
            full = posixpath.normpath(posixpath.join(base, unquote(href.split("#")[0])))
            self.manifest[iid] = ManifestItem(
                id=iid,
                href=full,
                media_type=(_attr(item, "media-type") or "").lower(),
                properties=(_attr(item, "properties") or "").lower(),
            )
        self.spine = []
        for spine in _iter_local(self.opf_root, "spine"):
            self.spine_toc_id = _attr(spine, "toc")
            for ref in _iter_local(spine, "itemref"):
                idref = _attr(ref, "idref")
                if idref in self.manifest and (_attr(ref, "linear") or "yes").lower() != "no":
                    self.spine.append(idref)
            break
        if not self.spine:  # some generators forget the spine
            self.spine = [i.id for i in self.manifest.values() if "html" in i.media_type]

    # ------------------------------------------------------------------ metadata
    def read_metadata(self) -> EpubMetadata:
        assert self.opf_root is not None
        meta = EpubMetadata(opf_path=self.opf_path, epub_version=self.opf_root.get("version"))
        md = next(_iter_local(self.opf_root, "metadata"), None)
        if md is None:
            meta.warnings.append("Bloc <metadata> absent")
            md = etree.Element("metadata")

        # EPUB3 refinements: <meta refines="#id" property="role">aut</meta>
        refines: dict[str, dict[str, str]] = {}
        for m in _iter_local(md, "meta"):
            ref = (m.get("refines") or "").lstrip("#")
            prop = m.get("property")
            if ref and prop:
                refines.setdefault(ref, {})[prop] = _text(m)

        titles: list[tuple[str, str]] = []
        for t in _iter_local(md, "title"):
            txt = _text(t)
            if txt:
                kind = refines.get(t.get("id") or "", {}).get("title-type", "")
                titles.append((txt, kind))
        main = [t for t, k in titles if k in ("", "main")]
        meta.title = main[0] if main else (titles[0][0] if titles else None)
        subs = [t for t, k in titles if k == "subtitle"]
        meta.subtitle = subs[0] if subs else None

        for c in _iter_local(md, "creator"):
            name = _text(c)
            if not name:
                continue
            role = (_attr(c, "role") or refines.get(c.get("id") or "", {}).get("role") or "aut").lower()
            (meta.authors if role in ("aut", "author", "") else meta.contributors).append(name)
        for c in _iter_local(md, "contributor"):
            name = _text(c)
            if name:
                meta.contributors.append(name)

        def first(tag: str) -> str | None:
            el = next(_iter_local(md, tag), None)
            return (_text(el) or None) if el is not None else None

        meta.publisher = first("publisher")
        meta.date = first("date")
        lang = first("language")
        meta.language = lang.lower().replace("_", "-") if lang else None
        desc = first("description")
        if desc:
            meta.description = _strip_html(desc)[:5000]
        meta.subjects = [s for s in (_text(e) for e in _iter_local(md, "subject")) if s]

        for ident in _iter_local(md, "identifier"):
            val = _text(ident)
            if val:
                meta.identifiers.append(val)
                scheme = (_attr(ident, "scheme") or "").lower()
                isbn = find_isbn(val, strict=scheme != "isbn")
                if isbn and not meta.isbn:
                    meta.isbn = isbn

        # Series: calibre convention then EPUB3 collections.
        for m in _iter_local(md, "meta"):
            name = (m.get("name") or "").lower()
            if name == "calibre:series" and m.get("content"):
                meta.series = m.get("content").strip() or None
            elif name == "calibre:series_index" and m.get("content"):
                meta.series_index = _to_float(m.get("content"))
        if not meta.series:
            for m in _iter_local(md, "meta"):
                if m.get("property") == "belongs-to-collection":
                    mid = m.get("id") or ""
                    ctype = refines.get(mid, {}).get("collection-type", "series")
                    if ctype in ("series", "set"):
                        meta.series = _text(m) or None
                        meta.series_index = _to_float(refines.get(mid, {}).get("group-position"))
                        break

        meta.cover_href = self._find_cover(md)
        try:
            meta.toc = self.read_toc()
        except EpubError as e:
            meta.warnings.append(f"Table des matières illisible : {e}")
        meta.spine_count = len(self.spine)
        meta.chapter_count = len(meta.toc) if meta.toc else meta.spine_count
        return meta

    def _find_cover(self, md: etree._Element) -> str | None:
        items = list(self.manifest.values())
        for it in items:  # EPUB3
            if "cover-image" in it.properties.split():
                return it.href
        for m in _iter_local(md, "meta"):  # EPUB2
            if (m.get("name") or "").lower() == "cover":
                cid = m.get("content") or ""
                it = self.manifest.get(cid)
                if it and it.media_type in _IMAGE_TYPES:
                    return it.href
                for i in items:  # some files put the href instead of the id
                    if i.href.endswith(cid) and i.media_type in _IMAGE_TYPES:
                        return i.href
        assert self.opf_root is not None
        base = posixpath.dirname(self.opf_path or "")
        for ref in _iter_local(self.opf_root, "reference"):
            if (ref.get("type") or "").lower() in ("cover", "coverimagestandard"):
                href = posixpath.normpath(
                    posixpath.join(base, unquote((ref.get("href") or "").split("#")[0]))
                )
                img = self._image_from_page(href)
                if img:
                    return img
        for it in items:
            if it.media_type in _IMAGE_TYPES and ("cover" in it.id.lower() or "cover" in it.href.lower()):
                return it.href
        return None

    def _image_from_page(self, href: str) -> str | None:
        if any(href.lower().endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".gif", ".webp")):
            return href if self._resolve(href) else None
        try:
            doc = lxml_html.fromstring(self.read_member(href, MAX_XML_BYTES), parser=_HTML_PARSER)
        except Exception:
            return None
        for el in doc.iter():
            tag = _local(el.tag)
            src = el.get("src") if tag == "img" else (_attr(el, "href") if tag == "image" else None)
            if src:
                full = posixpath.normpath(posixpath.join(posixpath.dirname(href), unquote(src)))
                if self._resolve(full):
                    return full
        return None

    def read_cover(self) -> bytes | None:
        meta_cover = None
        try:
            assert self.opf_root is not None
            md = next(_iter_local(self.opf_root, "metadata"), etree.Element("metadata"))
            meta_cover = self._find_cover(md)
            return self.read_member(meta_cover, MAX_IMAGE_BYTES) if meta_cover else None
        except EpubError:
            return None

    # ------------------------------------------------------------------ toc
    def read_toc(self) -> list[str]:
        entries: list[str] = []
        nav = next((i for i in self.manifest.values() if "nav" in i.properties.split()), None)
        if nav is not None:
            root = lxml_html.fromstring(self.read_member(nav.href, MAX_XML_BYTES), parser=_HTML_PARSER)
            navs = [n for n in root.iter() if _local(n.tag) == "nav"]
            toc_nav = next(
                (n for n in navs if "toc" in (_attr(n, "type") or "").lower()), navs[0] if navs else None
            )
            if toc_nav is not None:
                for a in toc_nav.iter():
                    if _local(a.tag) == "a":
                        t = _text(a)
                        if t:
                            entries.append(t)
        if not entries:
            ncx = self.manifest.get(self.spine_toc_id or "") or next(
                (i for i in self.manifest.values() if i.media_type == "application/x-dtbncx+xml"), None
            )
            if ncx is not None:
                root = self._parse_xml(ncx.href)
                for np_ in _iter_local(root, "navpoint"):
                    label = next(_iter_local(np_, "text"), None)
                    if label is not None and _text(label):
                        entries.append(_text(label))
        return entries[:MAX_TOC_ENTRIES]

    # ------------------------------------------------------------------ text
    def spine_items(self) -> list[ManifestItem]:
        return [self.manifest[i] for i in self.spine if i in self.manifest]

    def document_text(self, item: ManifestItem) -> str:
        try:
            data = self.read_member(item.href, MAX_HTML_BYTES)
        except EpubError:
            return ""
        return html_to_text(data)

    def iter_texts(self) -> Iterator[tuple[ManifestItem, str]]:
        for item in self.spine_items():
            if "html" in item.media_type or item.href.lower().endswith((".xhtml", ".html", ".htm")):
                yield item, self.document_text(item)


def html_to_text(data: bytes) -> str:
    if not data.strip():
        return ""
    try:
        doc = lxml_html.document_fromstring(data, parser=_HTML_PARSER)
    except (etree.ParserError, ValueError, etree.XMLSyntaxError):
        return ""
    for bad in list(doc.iter("script", "style", "head")):
        bad.drop_tree()
    for el in doc.iter():
        if _local(el.tag) in _BLOCK_TAGS:
            el.tail = "\n" + (el.tail or "")
    raw = doc.text_content()
    lines = (collapse_ws(line) for line in raw.splitlines())
    return "\n".join(line for line in lines if line)


def _strip_html(s: str) -> str:
    if "<" not in s:
        return collapse_ws(s)
    try:
        return collapse_ws(lxml_html.fromstring(f"<div>{s}</div>", parser=_HTML_PARSER).text_content())
    except Exception:
        return collapse_ws(re.sub(r"<[^>]+>", " ", s))


def _to_float(v: str | None) -> float | None:
    if v is None:
        return None
    try:
        f = float(str(v).replace(",", ".").strip())
    except ValueError:
        return None
    return f if 0 <= f < 10000 else None


def read_epub_metadata(path: str) -> EpubMetadata:
    with EpubReader(path) as r:
        return r.read_metadata()


def read_epub_cover(path: str) -> bytes | None:
    try:
        with EpubReader(path) as r:
            return r.read_cover()
    except EpubError:
        return None


def find_isbn_in_text(text: str) -> str | None:
    m = re.search(r"ISBN(?:[- ]?1[03])?\s*:?\s*([0-9][0-9\- ]{8,16}[0-9Xx])", text)
    return find_isbn(m.group(1)) if m else None
