"""Plan builder: turns classifications into *proposals*. It never touches the disk (read-only checks)."""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.config.settings import AppConfig
from epub_librarian.core.models import (
    BookFile,
    Classification,
    ConfidenceLevel,
    DuplicateGroup,
    Proposal,
    ProposalAction,
)
from epub_librarian.metadata.series import format_series_number, parse_series
from epub_librarian.metadata.titles import clean_title
from epub_librarian.organizer.coherence import harmonize
from epub_librarian.organizer.naming import author_display, build_filename, folder_name
from epub_librarian.organizer.sanitize import sanitize_filename


@dataclass
class Plan:
    source: str
    destination: str
    proposals: list[Proposal]
    duplicates: list[DuplicateGroup] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def by_path(self) -> dict[str, Proposal]:
        return {p.source_path: p for p in self.proposals}

    def selected_changes(self) -> list[Proposal]:
        return [p for p in self.proposals if p.selected and p.will_change and p.destination_path]

    def stats(self) -> dict[str, int]:
        c = Counter(p.level.value for p in self.proposals if p.action != ProposalAction.SKIP or not p.error)
        return {
            "total": len(self.proposals),
            "high": c.get("high", 0),
            "review": c.get("review", 0),
            "low": c.get("low", 0),
            "errors": sum(1 for p in self.proposals if p.error),
            "duplicates": sum(1 for p in self.proposals if p.duplicate_group is not None),
            "duplicate_groups": len(self.duplicates),
            "selected": len(self.selected_changes()),
            "unchanged": sum(1 for p in self.proposals if p.action == ProposalAction.NONE),
        }


def _same_content(path: str, sha256: str) -> bool:
    from epub_librarian.filesystem.hashing import sha256_file

    try:
        return sha256_file(path) == sha256
    except OSError:
        return False


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(p)))


class Planner:
    def __init__(self, config: AppConfig, taxonomy: Taxonomy) -> None:
        self.config = config
        self.taxonomy = taxonomy
        self._exact_extra: set[str] = set()

    # ------------------------------------------------------------------ folders
    def folder_parts(self, cls: Classification, genre_counts: Counter[tuple[str, str | None]]) -> list[str]:
        org = self.config.organization
        parts: list[str] = []
        type_folder = self.taxonomy.type_folder(cls.book_type)
        if org.group_by_type and type_folder:
            parts.append(type_folder)
        if org.group_by_genre and self.taxonomy.has_genres(cls.book_type):
            gf = self.taxonomy.genre_folder(cls.book_type, cls.genre)
            shelf = self.taxonomy.shelf(cls.book_type, cls.genre)
            if gf is None or genre_counts[(cls.book_type, shelf)] < org.min_books_per_genre:
                gf = self.taxonomy.misc_folder(cls.book_type)
            if gf:
                parts.append(gf)
        elif not org.group_by_type and type_folder:
            # Types without genres (Poésie, Théâtre, BD, Manga...) act as the "genre" level.
            parts.append(type_folder)
        if org.group_by_author:
            parts.append(
                author_display(cls.authors[0], self.config.naming.author_format)
                if cls.authors
                else org.unknown_author
            )
        if org.group_by_series and cls.series:
            parts.append(cls.series)
        parts = parts[: org.max_depth]
        return [folder_name(p) for p in parts]

    def _in_series_folder(self, cls: Classification, parts: list[str]) -> bool:
        return bool(
            cls.series
            and parts
            and parts[-1] == folder_name(cls.series)
            and self.config.organization.group_by_series
        )

    # ------------------------------------------------------------------ plan
    def build(
        self,
        books: list[BookFile],
        classifications: dict[str, Classification],
        duplicates: list[DuplicateGroup],
        source: str,
        destination: str,
    ) -> Plan:
        conf = self.config.confidence
        dest_root = os.path.abspath(destination)
        if self.config.organization.keep_volumes_together:
            classifications = harmonize(
                books,
                classifications,
                self.taxonomy.shelf,
                author_consistency=self.config.organization.author_genre_consistency,
            )

        dup_of: dict[str, DuplicateGroup] = {}
        for g in duplicates:
            for p in g.paths:
                dup_of[p] = g

        genre_counts: Counter[tuple[str, str | None]] = Counter()
        for b in books:
            c = classifications.get(b.sha256)
            if c is not None and c.confidence >= conf.review:
                genre_counts[(c.book_type, self.taxonomy.shelf(c.book_type, c.genre))] += 1

        # Inside a group, extra copies of a byte-identical file are "exact" duplicates.
        self._exact_extra: set[str] = set()
        by_sha_in_group: dict[tuple[int, str], list[BookFile]] = {}
        book_by_path = {b.path: b for b in books}
        for g in duplicates:
            for p in g.paths:
                bb = book_by_path.get(p)
                if bb is not None:
                    by_sha_in_group.setdefault((g.group_id, bb.sha256), []).append(bb)
        for (gid, _sha), same in by_sha_in_group.items():
            if len(same) < 2:
                continue
            g = next(x for x in duplicates if x.group_id == gid)
            paths = [x.path for x in same]
            keep = (
                g.best_path
                if g.best_path in paths
                else min(paths, key=lambda q: (not q.startswith(dest_root), len(q), q))
            )
            self._exact_extra.update(q for q in paths if q != keep)

        proposals: list[Proposal] = []
        for b in books:
            cls = classifications.get(b.sha256)
            proposals.append(self._propose(b, cls, dup_of.get(b.path), genre_counts, dest_root))

        self._number_same_titles(proposals)
        self._resolve_collisions(proposals, dest_root)
        return Plan(
            source=os.path.abspath(source), destination=dest_root, proposals=proposals, duplicates=duplicates
        )

    def _propose(
        self,
        b: BookFile,
        cls: Classification | None,
        group: DuplicateGroup | None,
        genre_counts: Counter[tuple[str, str | None]],
        dest_root: str,
    ) -> Proposal:
        cfg = self.config
        conf = cfg.confidence
        org = cfg.organization
        if not b.is_valid or cls is None:
            return Proposal(
                source_path=b.path, sha256=b.sha256, action=ProposalAction.SKIP, destination_path=None,
                folder_parts=[], filename=None, level=ConfidenceLevel.LOW, confidence=0.0, selected=False,
                classification=cls, error=b.error or "Non analysé",
                notes=["Fichier illisible ou protégé : laissé en place"],
            )  # fmt: skip

        level = ConfidenceLevel.from_score(cls.confidence, conf.automatic, conf.review)
        notes: list[str] = list(cls.warnings)
        if cls.series and cls.confidences.get("series", 0.0) < conf.series:
            notes.append(f"Série « {cls.series} » incertaine : non utilisée (à confirmer)")
            cls = Classification.from_dict({**cls.to_dict(), "series": None, "series_number": None})
        use_number = (
            cls.series_number is not None and cls.confidences.get("series_number", 0.0) >= conf.series_number
        )
        if cls.series_number is not None and not use_number:
            notes.append("Numéro de tome incertain : non utilisé dans le nom (à confirmer)")

        if level == ConfidenceLevel.LOW:
            action = ProposalAction.UNSORTED
            parts = [folder_name(org.unsorted_folder)]
            stem = os.path.splitext(b.filename)[0]
            filename = sanitize_filename(stem, b.extension or ".epub", cfg.naming.max_filename_length)
            selected = conf.preselect_low
            notes.append("Confiance faible : proposé dans « A Trier »")
        else:
            action = ProposalAction.MOVE
            parts = self.folder_parts(cls, genre_counts)
            filename = self._filename(cls, parts, dest_root, use_number, b.extension or ".epub")
            selected = conf.preselect_high if level == ConfidenceLevel.HIGH else conf.preselect_review

        dup_id = None
        if group is not None:
            dup_id = group.group_id
            is_best = group.best_path == b.path
            resolution = group.resolution
            if resolution == "default":
                exact_copy = b.path in self._exact_extra or (group.kind == "exact" and not is_best)
                resolution = "keep_best" if exact_copy else "keep_all"
                is_best = not exact_copy
            if resolution == "ignore":
                action, selected = ProposalAction.SKIP, False
                notes.append(f"Doublon (groupe {group.group_id}) ignoré")
            elif resolution == "keep_best" and not is_best:
                action = ProposalAction.DUPLICATE
                parts = [folder_name(org.duplicates_folder)]
                # an explicit user choice is pre-selected; the default proposal must be validated
                selected = group.resolution == "keep_best"
                exact = group.kind == "exact" or b.path in self._exact_extra
                notes.append(
                    f"Doublon {'exact' if exact else 'probable'} : copie proposée dans « {org.duplicates_folder} » (jamais supprimée)"
                )
            else:
                if group.kind == "format":
                    notes.append(f"Même livre présent dans un autre format — groupe {group.group_id}")
                else:
                    kind = "exact" if group.kind == "exact" else f"probable ({int(group.confidence * 100)} %)"
                    notes.append(f"Doublon {kind} — groupe {group.group_id}")

        dest = os.path.join(dest_root, *parts, filename) if filename else None
        if dest and _norm(dest) == _norm(b.path):
            action, selected = ProposalAction.NONE, False
            notes.append("Déjà à la bonne place")
        return Proposal(
            source_path=b.path, sha256=b.sha256, action=action, destination_path=dest, folder_parts=parts,
            filename=filename, level=level, confidence=cls.confidence, selected=selected and action != ProposalAction.SKIP,
            classification=cls, duplicate_group=dup_id, notes=notes,
        )  # fmt: skip

    def _filename(
        self, cls: Classification, parts: list[str], dest_root: str, use_number: bool, ext: str = ".epub"
    ) -> str:
        n = self.config.naming
        unknown = self.config.organization.unknown_author
        in_series = self._in_series_folder(cls, parts)
        name = build_filename(cls, n, unknown, in_series, use_number, ext=ext)
        if n.max_path_length:
            folder_len = len(os.path.join(dest_root, *parts)) + 1
            room = n.max_path_length - folder_len
            if len(name) > room:
                name = build_filename(cls, n, unknown, in_series, use_number, max_len=max(40, room), ext=ext)
        return name

    def _volume_hint(self, p: Proposal) -> float | None:
        c = p.classification
        if c is not None and c.series_number is not None:
            return c.series_number
        info = parse_series(clean_title(os.path.splitext(os.path.basename(p.source_path))[0]) or "")
        return info.number if info else None

    def _number_same_titles(self, proposals: list[Proposal]) -> None:
        """ "Akira Book 02.pdf", "Akira Book 03.pdf" (same title, same folder) -> "Akira 02.pdf", "Akira 03.pdf"
        rather than "Akira.pdf", "Akira (2).pdf": the volume order stays visible."""
        groups: dict[str, list[Proposal]] = {}
        for p in proposals:
            if p.action == ProposalAction.MOVE and p.destination_path:
                groups.setdefault(_norm(p.destination_path), []).append(p)
        pad = self.config.naming.number_padding
        for members in groups.values():
            if len(members) < 2:
                continue
            hints = [self._volume_hint(p) for p in members]
            known = [h for h in hints if h is not None]
            if len(set(known)) != len(known) or not known:
                continue  # no usable / ambiguous numbers: the generic " (2)" suffix will apply
            for p, h in zip(members, hints, strict=True):
                if h is None or not p.destination_path:
                    continue
                folder, name = os.path.split(p.destination_path)
                stem, ext = os.path.splitext(name)
                number = format_series_number(h, pad)
                new = sanitize_filename(f"{stem} {number}", ext, self.config.naming.max_filename_length)
                p.destination_path = os.path.join(folder, new)
                p.filename = new
                p.notes.append(f"Même titre que d'autres livres : numéro de tome {number} ajouté au nom")

    def _resolve_collisions(self, proposals: list[Proposal], dest_root: str) -> None:
        """Two books -> same name: add " (2)". An existing different file is never overwritten."""
        sources = {_norm(p.source_path) for p in proposals}
        taken: set[str] = set()
        # Files staying in place keep their name first.
        for p in proposals:
            if p.action == ProposalAction.NONE and p.destination_path:
                taken.add(_norm(p.destination_path))
        for p in proposals:
            if not p.will_change or not p.destination_path:
                continue
            if (
                p.action == ProposalAction.MOVE
                and os.path.isfile(p.destination_path)
                and _norm(p.destination_path) not in sources
                and _same_content(p.destination_path, p.sha256)
            ):
                # The very same book is already in the library: propose the duplicates folder.
                org = self.config.organization
                p.action = ProposalAction.DUPLICATE
                p.selected = False
                p.folder_parts = [folder_name(org.duplicates_folder)]
                p.destination_path = os.path.join(dest_root, *p.folder_parts, p.filename or "")
                p.notes.append("Ce livre est déjà présent dans la bibliothèque (fichier identique)")
            base, ext = os.path.splitext(p.destination_path)
            candidate = p.destination_path
            i = 1
            while True:
                key = _norm(candidate)
                occupied_on_disk = os.path.lexists(candidate) and key not in sources
                # a file that is itself going to move away frees its name, but we stay conservative:
                # names of files currently on disk are never reused within the same batch.
                if (
                    key not in taken
                    and not occupied_on_disk
                    and not (key in sources and key != _norm(p.source_path))
                ):
                    break
                i += 1
                candidate = f"{base} ({i}){ext}"
            if i > 1:
                p.notes.append(f"Nom déjà utilisé : suffixe « ({i}) » ajouté")
                p.filename = os.path.basename(candidate)
            p.destination_path = candidate
            taken.add(_norm(candidate))
