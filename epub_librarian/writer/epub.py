"""EPUB metadata writer: rewrites the OPF only, verifies every other entry, atomic swap."""

from __future__ import annotations

import os
import shutil
import zipfile
from datetime import datetime, timezone

from lxml import etree

from epub_librarian.core.errors import EpubError, FileOperationError
from epub_librarian.core.text import fold
from epub_librarian.epub.reader import MAX_XML_BYTES, EpubReader
from epub_librarian.filesystem.hashing import sha256_file
from epub_librarian.metadata.authors import display_name
from epub_librarian.metadata.isbn import find_isbn
from epub_librarian.metadata.series import format_series_number
from epub_librarian.writer import MetadataUpdate, MetadataWriteSkipped, WriteResult
from epub_librarian.writer.common import check_unchanged, cleanup, swap_in, temp_path_for

OPF = "http://www.idpf.org/2007/opf"
DC = "http://purl.org/dc/elements/1.1/"
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=False)
_DRM_FILES = ("meta-inf/rights.xml",)


def _local(el: etree._Element) -> str:
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def _attr(el: etree._Element, name: str) -> str | None:
    for k, v in el.attrib.items():
        if k.rsplit("}", 1)[-1] == name:
            return v
    return None


def _drm_protected(zf: zipfile.ZipFile, opf_path: str) -> bool:
    names = {n.lower(): n for n in zf.namelist()}
    if any(n in names for n in _DRM_FILES):
        return True
    enc = names.get("meta-inf/encryption.xml")
    if enc is None:
        return False
    data = zf.read(enc)
    # Font obfuscation (IDPF / Adobe) is harmless; real DRM encrypts content documents.
    return b".xhtml" in data or b".html" in data or opf_path.encode() in data


def update_opf(opf_bytes: bytes, upd: MetadataUpdate) -> bytes:
    try:
        root = etree.fromstring(opf_bytes, _PARSER)
    except etree.XMLSyntaxError as e:
        raise MetadataWriteSkipped(f"OPF invalide, métadonnées non modifiées : {e}") from e
    tree = root.getroottree()
    epub3 = (root.get("version") or "2.0").startswith("3")
    md = next((e for e in root.iter() if _local(e) == "metadata"), None)
    if md is None:
        raise MetadataWriteSkipped("Bloc <metadata> absent")
    ids = {e.get("id") for e in root.iter() if e.get("id")}

    def new_id(prefix: str) -> str:
        i = 1
        while f"{prefix}{i}" in ids:
            i += 1
        ids.add(f"{prefix}{i}")
        return f"{prefix}{i}"

    def refines_of(el: etree._Element) -> list[etree._Element]:
        eid = el.get("id")
        if not eid:
            return []
        return [m for m in md if _local(m) == "meta" and m.get("refines") == f"#{eid}"]

    def remove(el: etree._Element) -> None:
        for m in refines_of(el):
            md.remove(m)
        md.remove(el)

    def dc(name: str, text: str) -> etree._Element:
        el = etree.SubElement(md, f"{{{DC}}}{name}")
        el.text = text
        return el

    def meta3(prop: str, text: str, refines: str | None = None, **attrs: str) -> etree._Element:
        m = etree.SubElement(md, f"{{{OPF}}}meta" if md.tag.startswith(f"{{{OPF}}}") else "meta")
        m.set("property", prop)
        if refines:
            m.set("refines", f"#{refines}")
        for k, v in attrs.items():
            m.set(k, v)
        m.text = text
        return m

    def meta2(name: str, content: str) -> etree._Element:
        m = etree.SubElement(md, f"{{{OPF}}}meta" if md.tag.startswith(f"{{{OPF}}}") else "meta")
        m.set("name", name)
        m.set("content", content)
        return m

    # ---- title (the main one; subtitles and other titles are kept)
    if upd.title:
        titles = [e for e in md if _local(e) == "title"]
        main = None
        for t in titles:
            kind = next((m.text for m in refines_of(t) if m.get("property") == "title-type"), None)
            if kind in (None, "main"):
                main = t
                break
        if main is None:
            main = dc("title", upd.title)
            md.remove(main)
            md.insert(0, main)
        main.text = upd.title

    # ---- authors: "First Last" + file-as "Last, First" (sorting in e-readers)
    if upd.authors:
        old = [
            e for e in md
            if _local(e) == "creator"
            and ((_attr(e, "role") or next((m.text for m in refines_of(e) if m.get("property") == "role"), "aut")) or "aut")
            .lower() in ("aut", "author", "")
        ]  # fmt: skip
        pos = md.index(old[0]) if old else min(len(md), 1)
        for e in old:
            remove(e)
        for i, canon in enumerate(upd.authors):
            el = etree.Element(f"{{{DC}}}creator")
            el.text = display_name(canon)
            md.insert(min(pos + i, len(md)), el)
            if epub3:
                cid = new_id("creator")
                el.set("id", cid)
                meta3("role", "aut", cid, scheme="marc:relators")
                meta3("file-as", canon, cid)
            else:
                el.set(f"{{{OPF}}}role", "aut")
                el.set(f"{{{OPF}}}file-as", canon)

    # ---- language (only when missing: an explicit language is respected, unless the user changed it)
    langs = [e for e in md if _local(e) == "language" and (e.text or "").strip()]
    if upd.language and not langs:
        dc("language", upd.language)
    elif upd.language and upd.replace_language:
        langs[0].text = upd.language

    # ---- series: calibre convention + EPUB3 collection
    if upd.series:
        for e in list(md):
            if _local(e) != "meta":
                continue
            if (e.get("name") or "").lower() in ("calibre:series", "calibre:series_index"):
                md.remove(e)
            elif e.get("property") == "belongs-to-collection":
                remove(e)
        meta2("calibre:series", upd.series)
        if upd.series_index is not None:
            meta2("calibre:series_index", format_series_number(upd.series_index, 1))
        if epub3:
            sid = new_id("series")
            col = meta3("belongs-to-collection", upd.series)
            col.set("id", sid)
            meta3("collection-type", "series", sid)
            if upd.series_index is not None:
                meta3("group-position", format_series_number(upd.series_index, 1), sid)

    # ---- subjects (added; removed only for a genre the user replaced)
    drop = {fold(s) for s in upd.remove_subjects} - {fold(s) for s in upd.subjects}
    for e in [e for e in md if _local(e) == "subject" and fold((e.text or "").strip()) in drop]:
        remove(e)
    have = {(e.text or "").strip().lower() for e in md if _local(e) == "subject"}
    for s in upd.subjects:
        if s.lower() not in have:
            dc("subject", s)
            have.add(s.lower())

    # ---- ISBN (added if missing; the unique identifier is never touched)
    if upd.isbn:
        present = any(find_isbn(e.text or "") == upd.isbn for e in md if _local(e) == "identifier")
        if not present:
            if epub3:
                dc("identifier", f"urn:isbn:{upd.isbn}")
            else:
                dc("identifier", upd.isbn).set(f"{{{OPF}}}scheme", "ISBN")

    # ---- EPUB3: last modification date (required by the specification)
    if epub3:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        mod = next((e for e in md if _local(e) == "meta" and e.get("property") == "dcterms:modified"), None)
        if mod is None:
            meta3("dcterms:modified", now)
        else:
            mod.text = now
    return etree.tostring(tree, xml_declaration=True, encoding="utf-8")


def _rebuild(path: str, replace: dict[str, bytes]) -> str:
    """Write a copy of the archive with some entries replaced; returns the verified temp path."""
    tmp = temp_path_for(path)
    try:
        with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", allowZip64=True) as zout:
            infos = zin.infolist()
            infos.sort(key=lambda i: i.filename != "mimetype")  # mimetype must stay first
            for info in infos:
                zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                zi.external_attr = info.external_attr
                zi.create_system = info.create_system
                zi.comment = info.comment
                if info.filename == "mimetype":
                    zi.compress_type = zipfile.ZIP_STORED
                elif info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    zi.compress_type = info.compress_type
                else:
                    zi.compress_type = zipfile.ZIP_DEFLATED
                if info.filename in replace:
                    zout.writestr(zi, replace[info.filename])
                else:
                    zi.file_size = info.file_size
                    with zin.open(info) as src, zout.open(zi, "w", force_zip64=info.file_size > 2**31) as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
            zout.comment = zin.comment
        # Verification: same entries, same content (CRC) for everything we did not replace.
        with zipfile.ZipFile(path) as zorig, zipfile.ZipFile(tmp) as znew:
            orig = {i.filename: i.CRC for i in zorig.infolist()}
            new = {i.filename: i.CRC for i in znew.infolist()}
            if set(orig) != set(new):
                raise FileOperationError("Vérification échouée : contenu de l'archive différent")
            for name, crc in orig.items():
                if name not in replace and new[name] != crc:
                    raise FileOperationError(f"Vérification échouée : {name} altéré")
            if znew.testzip() is not None:
                raise FileOperationError("Vérification échouée : archive corrompue")
            for name, data in replace.items():
                if znew.read(name) != data:
                    raise FileOperationError("Vérification échouée : métadonnées mal écrites")
        return tmp
    except BaseException:
        cleanup(tmp)
        raise


def write_epub_metadata(path: str, upd: MetadataUpdate, changes: list[str]) -> WriteResult:
    original_size = os.path.getsize(path)
    original_sha = sha256_file(path)
    try:
        with EpubReader(path) as r:
            opf_path = r.opf_path or ""
            opf_bytes = r.read_member(opf_path, MAX_XML_BYTES)
            assert r._zip is not None
            if _drm_protected(r._zip, opf_path):
                raise MetadataWriteSkipped("EPUB protégé (DRM) : métadonnées non modifiées")
    except EpubError as e:
        raise MetadataWriteSkipped(f"EPUB illisible : {e}") from e
    new_opf = update_opf(opf_bytes, upd)
    tmp = _rebuild(path, {opf_path: new_opf})
    try:
        # Re-read through the normal reader: what an e-reader will see.
        from epub_librarian.epub.reader import read_epub_metadata

        check = read_epub_metadata(tmp)
        if upd.title and check.title != upd.title:
            raise FileOperationError("Vérification échouée : titre non relu")
        swap_in(tmp, path)
    finally:
        cleanup(tmp)
    return WriteResult(
        format="epub", backup=opf_bytes, backup_name=opf_path, original_size=original_size,
        original_sha=original_sha, new_size=os.path.getsize(path), new_sha=sha256_file(path), changed=changes,
    )  # fmt: skip


def restore_epub(path: str, opf_path: str, original_opf: bytes, expected_sha: str | None) -> None:
    check_unchanged(path, expected_sha)
    tmp = _rebuild(path, {opf_path: original_opf})
    try:
        swap_in(tmp, path)
    finally:
        cleanup(tmp)
