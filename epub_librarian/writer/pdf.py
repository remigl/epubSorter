"""PDF metadata writer: incremental update appended to the file, original bytes untouched."""

from __future__ import annotations

import hashlib
import io
import os

from lxml import etree

from epub_librarian.core.errors import FileOperationError
from epub_librarian.core.text import fold
from epub_librarian.filesystem.hashing import sha256_file
from epub_librarian.metadata.authors import display_name
from epub_librarian.writer import MetadataUpdate, MetadataWriteSkipped, WriteResult
from epub_librarian.writer.common import check_unchanged, cleanup, swap_in, temp_path_for

RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
DC = "http://purl.org/dc/elements/1.1/"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)


def _signed(reader: object) -> bool:
    try:
        acro = reader.trailer["/Root"].get("/AcroForm")  # type: ignore[attr-defined]
        if acro is None:
            return False
        acro = acro.get_object()
        return int(acro.get("/SigFlags", 0)) & 1 == 1 or any(
            f.get_object().get("/FT") == "/Sig" for f in acro.get("/Fields", [])
        )
    except Exception:
        return True  # unsure -> do not touch


def update_xmp(xml: bytes, upd: MetadataUpdate) -> bytes | None:
    """Update dc:title / dc:creator in an existing XMP packet. None if it cannot be done safely."""
    try:
        root = etree.fromstring(xml, _PARSER)
    except etree.XMLSyntaxError:
        return None
    desc = next(root.iter(f"{{{RDF}}}Description"), None)
    if desc is None:
        return None

    def container(prop: str, kind: str) -> etree._Element:
        el = next(root.iter(f"{{{DC}}}{prop}"), None)
        if el is None:
            el = etree.SubElement(desc, f"{{{DC}}}{prop}")
        for child in list(el):
            el.remove(child)
        el.text = None
        return etree.SubElement(el, f"{{{RDF}}}{kind}")

    if upd.title:
        li = etree.SubElement(container("title", "Alt"), f"{{{RDF}}}li")
        li.set(XML_LANG, "x-default")
        li.text = upd.title
    if upd.authors:
        seq = container("creator", "Seq")
        for a in upd.authors:
            etree.SubElement(seq, f"{{{RDF}}}li").text = display_name(a)
    return etree.tostring(root.getroottree(), encoding="utf-8")


def write_pdf_metadata(path: str, upd: MetadataUpdate, changes: list[str]) -> WriteResult:
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError as e:  # pragma: no cover
        raise MetadataWriteSkipped("pypdf absent") from e
    with open(path, "rb") as fh:
        original = fh.read()
    original_sha = hashlib.sha256(original).hexdigest()
    try:
        reader = PdfReader(io.BytesIO(original), strict=False)
    except Exception as e:
        raise MetadataWriteSkipped(f"PDF illisible : {e}") from e
    if reader.is_encrypted:
        raise MetadataWriteSkipped("PDF chiffré : métadonnées non modifiées")
    if _signed(reader):
        raise MetadataWriteSkipped("PDF signé numériquement : métadonnées non modifiées")
    pages = len(reader.pages)

    info: dict[str, str] = {}
    if upd.title:
        info["/Title"] = upd.title
    if upd.authors:
        info["/Author"] = "; ".join(display_name(a) for a in upd.authors)
    keywords = [
        k.strip()
        for k in str((reader.metadata or {}).get("/Keywords") or "").replace(";", ",").split(",")
        if k.strip()
    ]
    drop = {fold(s) for s in upd.remove_subjects} - {fold(s) for s in upd.subjects}
    keywords = [k for k in keywords if fold(k) not in drop]
    for s in upd.subjects:
        if s.lower() not in {k.lower() for k in keywords}:
            keywords.append(s)
    if keywords or drop:
        info["/Keywords"] = ", ".join(keywords)

    writer = PdfWriter(io.BytesIO(original), incremental=True)
    writer.add_metadata(info)
    try:
        xmp = reader.xmp_metadata
        if xmp is not None:
            new_xmp = update_xmp(xmp.stream.get_data(), upd)
            if new_xmp:
                writer.xmp_metadata = new_xmp
    except Exception:
        pass  # the Info dictionary is enough for most readers
    buf = io.BytesIO()
    writer.write(buf)
    data = buf.getvalue()
    if not data.startswith(original):
        raise FileOperationError("Mise à jour incrémentale invalide : fichier non modifié")
    check = PdfReader(io.BytesIO(data), strict=False)
    if len(check.pages) != pages or (upd.title and (check.metadata or {}).get("/Title") != upd.title):
        raise FileOperationError("Vérification échouée après écriture : fichier non modifié")

    tmp = temp_path_for(path)
    try:
        with open(tmp, "xb") as fh:
            fh.write(data)
        swap_in(tmp, path)
    finally:
        cleanup(tmp)
    return WriteResult(
        format="pdf", backup=b"", backup_name="", original_size=len(original), original_sha=original_sha,
        new_size=len(data), new_sha=hashlib.sha256(data).hexdigest(), changed=changes,
    )  # fmt: skip


def restore_pdf(path: str, original_size: int, original_sha: str, expected_sha: str | None) -> None:
    """Cut the appended update: the file becomes byte-for-byte the original."""
    check_unchanged(path, expected_sha)
    with open(path, "rb") as fh:
        head = fh.read(original_size)
    if hashlib.sha256(head).hexdigest() != original_sha:
        raise FileOperationError("Le début du fichier ne correspond plus à l'original : restauration annulée")
    tmp = temp_path_for(path)
    try:
        with open(tmp, "xb") as fh:
            fh.write(head)
        if sha256_file(tmp) != original_sha:
            raise FileOperationError("Restauration non vérifiée")
        swap_in(tmp, path)
    finally:
        cleanup(tmp)
    assert os.path.getsize(path) == original_size
