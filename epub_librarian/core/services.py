"""Application services: the single engine used by both the GUI and the CLI.

UI -> LibraryService -> (scanner, classifier, duplicates, planner, safe filesystem) -> SQLite
"""

from __future__ import annotations

import base64
import dataclasses
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any

from epub_librarian.classifier.engine import ClassificationEngine
from epub_librarian.classifier.taxonomy import Taxonomy
from epub_librarian.config.settings import AppConfig
from epub_librarian.core.errors import CancelledError, FileOperationError, LibrarianError
from epub_librarian.core.events import CancelToken, ProgressCallback, safe_progress
from epub_librarian.core.logging_setup import get_logger
from epub_librarian.core.models import (
    ApplyResult,
    BookFile,
    Classification,
    DuplicateGroup,
    Proposal,
    ProposalAction,
    UndoResult,
)
from epub_librarian.core.paths import default_database_path
from epub_librarian.core.scanner import EXTRACTOR_VERSION, INTERNAL_DIR, ScanResult, scan_directory
from epub_librarian.core.text import compact
from epub_librarian.database.db import Database
from epub_librarian.duplicates.detector import detect_duplicates
from epub_librarian.filesystem.hashing import sha256_file
from epub_librarian.filesystem.journal import JsonlJournal
from epub_librarian.filesystem.safe_ops import norm, remove_empty_dirs, safe_move
from epub_librarian.formats import extensions_for, read_metadata
from epub_librarian.llm.base import LocalLLMProvider
from epub_librarian.llm.factory import create_provider
from epub_librarian.metadata.author_resolver import AuthorGroup, resolve_authors
from epub_librarian.metadata.authors import canonical_author
from epub_librarian.organizer.planner import Plan, Planner
from epub_librarian.writer import MetadataUpdate, MetadataWriteSkipped, diff, restore_metadata, write_metadata

log = get_logger("service")


@dataclass
class AnalysisResult:
    scan: ScanResult
    classifications: dict[str, Classification] = field(default_factory=dict)  # sha256 -> (with overrides)
    duplicates: list[DuplicateGroup] = field(default_factory=list)
    llm_disabled_reason: str | None = None
    stats: dict[str, int] = field(default_factory=dict)

    @property
    def books(self) -> list[BookFile]:
        return self.scan.books


@dataclass
class LibraryState:
    """The organised library as it is on disk, and where the current rules would put each book."""

    root: str
    analysis: AnalysisResult
    plan: Plan

    def proposal(self, path: str) -> Proposal | None:
        return next((p for p in self.plan.proposals if p.source_path == path), None)


@dataclass
class EditResult:
    apply: ApplyResult
    moved: list[tuple[str, str]] = field(default_factory=list)  # (old path, new path)
    metadata_only: int = 0


class LibraryService:
    def __init__(
        self,
        config: AppConfig,
        db: Database | None = None,
        provider: LocalLLMProvider | None | str = "auto",
    ) -> None:
        self.config = config
        self.db = db or Database(config.database.path or default_database_path())
        self.taxonomy = Taxonomy.from_config(config.taxonomy, config.organization.genre_folders)
        self.provider = create_provider(config.llm) if provider == "auto" else provider  # type: ignore[assignment]
        self.planner = Planner(config, self.taxonomy)
        self.last_analysis: AnalysisResult | None = None
        self.recover_interrupted()

    def reconfigure(self, config: AppConfig, provider: LocalLLMProvider | None | str = "auto") -> None:
        self.config = config
        self.taxonomy = Taxonomy.from_config(config.taxonomy, config.organization.genre_folders)
        self.provider = create_provider(config.llm) if provider == "auto" else provider  # type: ignore[assignment]
        self.planner = Planner(config, self.taxonomy)

    def engine(self) -> ClassificationEngine:
        return ClassificationEngine(self.config, self.taxonomy, self.db, self.provider)

    # ------------------------------------------------------------------ scan / analyze
    def scan(
        self, source: str, progress: ProgressCallback | None = None, cancel: CancelToken | None = None
    ) -> ScanResult:
        if not os.path.isdir(source):
            raise LibrarianError(f"Dossier introuvable : {source}")
        return scan_directory(
            source, self.db, self.config.analysis.workers, progress, cancel,
            extensions=extensions_for(self.config.library.formats),
        )  # fmt: skip

    def analyze(
        self,
        source: str,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
        force: bool = False,
        library_root: str | None = None,
        remember: bool = True,
    ) -> AnalysisResult:
        progress = safe_progress(progress)
        scan = self.scan(source, lambda d, t, m: progress(d, t * 2 if t else 0, f"Lecture : {m}"), cancel)
        total = len(scan.books)
        engine = self.engine()
        classifications: dict[str, Classification] = {}
        unique: dict[str, BookFile] = {}
        for b in scan.books:
            unique.setdefault(b.sha256, b)
        done = 0
        workers = self.config.llm.concurrency if self.provider is not None else max(2, (os.cpu_count() or 2))
        progress(total, total * 2, "Analyse…")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(engine.classify, b, cancel, force): sha for sha, b in unique.items()}
            try:
                for fut in as_completed(futs):
                    if cancel:
                        cancel.raise_if_cancelled()
                    sha = futs[fut]
                    try:
                        classifications[sha] = fut.result()
                    except CancelledError:
                        raise
                    except Exception as e:  # one book must never stop the analysis
                        log.error("Classification failed for %s: %s", unique[sha].filename, e)
                        classifications[sha] = Classification(reason=f"Erreur d'analyse : {e}")
                    done += 1
                    progress(total + done * total // max(1, len(unique)), total * 2, unique[sha].filename)
            except BaseException:
                for f in futs:
                    f.cancel()
                raise
        overrides = self.db.all_overrides()
        for sha, ov in overrides.items():
            if sha in classifications:
                classifications[sha] = engine.apply_overrides(classifications[sha], ov)
        dups = detect_duplicates(scan.books, classifications, self.config.duplicates, library_root)
        for g in dups:
            log.info(
                "Duplicate detected (%s, %.0f%%): %s",
                g.kind,
                g.confidence * 100,
                " | ".join(os.path.basename(p) for p in g.paths),
            )
        for sha, c in classifications.items():
            if c.confidence < self.config.confidence.review and unique[sha].is_valid:
                log.warning("Low confidence classification: %s (%.2f)", unique[sha].filename, c.confidence)
        result = AnalysisResult(
            scan=scan, classifications=classifications, duplicates=dups,
            llm_disabled_reason=engine.llm_disabled_reason, stats=dict(engine.stats),
        )  # fmt: skip
        if remember:  # the library tab keeps its own analysis
            self.last_analysis = result
        progress(total * 2, total * 2, "Analyse terminée")
        return result

    # ------------------------------------------------------------------ plan
    def build_plan(self, analysis: AnalysisResult, destination: str, source: str | None = None) -> Plan:
        if not destination:
            raise LibrarianError("Aucun dossier de destination choisi")
        classifications = (
            self.unify_authors(analysis)
            if self.config.organization.unify_authors
            else analysis.classifications
        )
        plan = self.planner.build(
            analysis.books, classifications, analysis.duplicates, source or "", destination
        )
        # Checked / unchecked by the user in a previous session: restored.
        decisions = self.db.get_decisions()
        for p in plan.proposals:
            saved = decisions.get(decision_key(p))
            if saved is not None and p.will_change:
                p.selected = saved
        if self.config.metadata.write_on_apply:
            books = {b.path: b for b in analysis.books}
            for p in plan.proposals:
                if p.action == ProposalAction.MOVE and p.source_path in books:
                    upd = self.metadata_update(p)
                    changes = diff(books[p.source_path].metadata, upd) if upd else []
                    if changes:
                        p.notes.append("Métadonnées corrigées dans le fichier : " + ", ".join(changes))
        return plan

    # ------------------------------------------------------------------ authors
    def author_groups(self, analysis: AnalysisResult) -> list[AuthorGroup]:
        usage: Counter[str] = Counter()
        for b in analysis.books:
            c = analysis.classifications.get(b.sha256)
            if c is not None:
                for a in c.authors:
                    usage[a] += 1
        _, groups = resolve_authors(usage, self.db.author_aliases())
        return groups

    def unify_authors(self, analysis: AnalysisResult) -> dict[str, Classification]:
        """One spelling per person across the library (copies: the analysis itself is not modified)."""
        mapping: dict[str, str] = {}
        for g in self.author_groups(analysis):
            for v in g.variants:
                mapping[v] = g.canonical
        out: dict[str, Classification] = {}
        for sha, c in analysis.classifications.items():
            new_authors = [mapping.get(a, a) for a in c.authors]
            if new_authors == c.authors:
                out[sha] = c
                continue
            nc = Classification.from_dict(c.to_dict())
            seen: list[str] = []
            for a in new_authors:
                if a not in seen:
                    seen.append(a)
            nc.authors = seen
            changed = [f"« {a} » → « {b} »" for a, b in zip(c.authors, new_authors, strict=False) if a != b]
            nc.warnings = [*c.warnings, "Auteur unifié : " + ", ".join(changed)]
            out[sha] = nc
        return out

    def save_decisions(self, proposals: list[Proposal]) -> None:
        self.db.save_decisions({decision_key(p): p.selected for p in proposals if p.will_change})

    def rename_author(self, current: str, new: str, analysis: AnalysisResult | None = None) -> int:
        """Use ``new`` for every spelling of the author currently shown as ``current``. Returns the variants count."""
        new_canon = canonical_author(new) or new.strip()
        analysis = analysis or self.last_analysis
        variants = {current}
        if analysis is not None:
            for g in self.author_groups(analysis):
                if g.canonical == current or current in g.variants:
                    variants |= set(g.variants)
        for v in variants:
            self.db.set_author_override(compact(v), new_canon)
        self.db.set_author_override(compact(new_canon), new_canon)
        log.info("Auteur renommé partout : %s -> %s (%d variante(s))", current, new_canon, len(variants))
        return len(variants)

    def preview(self, source: str, destination: str, progress: ProgressCallback | None = None,
                cancel: CancelToken | None = None) -> Plan:  # fmt: skip
        analysis = self.analyze(source, progress, cancel, library_root=destination)
        return self.build_plan(analysis, destination, source)

    def set_overrides(self, sha256: str, overrides: dict[str, Any] | None) -> Classification | None:
        """Persist user corrections (they never touch the EPUB itself) and return the new classification."""
        self.db.set_overrides(sha256, overrides)
        if self.last_analysis is None:
            return None
        base = self.db.get_classification(sha256) or self.last_analysis.classifications.get(sha256)
        if base is None:
            return None
        new = self.engine().apply_overrides(base, overrides) if overrides else base
        self.last_analysis.classifications[sha256] = new
        return new

    # ------------------------------------------------------------------ apply
    def apply_plan(
        self,
        plan: Plan,
        proposals: list[Proposal] | None = None,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
        analysis: AnalysisResult | None = None,
    ) -> ApplyResult:
        progress = safe_progress(progress)
        analysis = analysis or self.last_analysis
        todo = [
            p
            for p in (proposals if proposals is not None else plan.selected_changes())
            if p.will_change and p.destination_path
        ]
        if not todo:
            return ApplyResult(batch_id=None)
        mode = self.config.organization.mode
        batch_id = self.db.create_batch(
            "organize", f"{len(todo)} fichier(s)", plan.source, plan.destination, mode
        )
        result = ApplyResult(batch_id=batch_id)
        journal = JsonlJournal(plan.destination, batch_id) if self.config.safety.create_backup_log else None
        books = {b.path: b for b in (analysis.books if analysis else [])}
        log.info("Applying %d operations (batch %d, mode %s)", len(todo), batch_id, mode)
        try:
            for i, p in enumerate(todo, 1):
                if cancel and cancel.cancelled:
                    result.skipped += len(todo) - i + 1
                    log.warning("Organisation interrupted by the user")
                    break
                progress(i - 1, len(todo), os.path.basename(p.source_path))
                self._apply_one(p, batch_id, books.get(p.source_path), journal, result, plan.destination)
            progress(len(todo), len(todo), "Terminé")
        finally:
            if journal:
                journal.close()
            status = (
                "applied"
                if result.failed == 0 and result.skipped == 0
                else ("partial" if result.done else "failed")
            )
            self.db.set_batch_status(batch_id, status)
        log.info(
            "Batch %d: %d done, %d failed, %d skipped", batch_id, result.done, result.failed, result.skipped
        )
        return result

    def _apply_one(
        self, p: Proposal, batch_id: int, book: BookFile | None, journal: JsonlJournal | None,
        result: ApplyResult, root: str, *, copy_only: bool | None = None, write_meta: bool | None = None,
        edited_from: Classification | None = None,
    ) -> None:  # fmt: skip
        if copy_only is None:
            copy_only = self.config.organization.mode == "copy"
        op = "copy" if copy_only else "move"
        assert p.destination_path is not None
        op_id = self.db.add_operation(
            batch_id, op, p.source_path, p.destination_path, p.sha256, book.size if book else None
        )
        if journal:
            journal.write(
                op_id=op_id,
                op=op,
                status="pending",
                src=p.source_path,
                dst=p.destination_path,
                sha256=p.sha256,
            )
        try:
            outcome = safe_move(
                p.source_path,
                p.destination_path,
                root=root,
                expected_size=book.size if book else None,
                expected_mtime_ns=book.mtime_ns if book else None,
                expected_sha=p.sha256,
                copy_only=copy_only,
                on_dir_created=lambda d: self.db.add_created_dir(batch_id, d),
            )
        except (FileOperationError, OSError) as e:
            self.db.update_operation(op_id, "failed", str(e))
            if journal:
                journal.write(op_id=op_id, status="failed", error=str(e))
            result.failed += 1
            result.errors.append((p.source_path, str(e)))
            log.error("Move failed, file left untouched: %s (%s)", p.source_path, e)
            return
        self.db.update_operation(op_id, "done")
        if journal:
            journal.write(op_id=op_id, status="done", mode=outcome.mode)
        if not copy_only:
            self.db.mark_file_moved(p.source_path, p.destination_path)
        else:
            st = os.stat(p.destination_path)
            self.db.upsert_file(p.destination_path, p.sha256, st.st_size, st.st_mtime_ns)
        result.done += 1
        log.info("Move completed: %s -> %s", os.path.basename(p.source_path), p.destination_path)
        if write_meta is None:
            write_meta = self.config.metadata.write_on_apply and p.action == ProposalAction.MOVE
        if write_meta and p.classification:
            self._write_metadata(p, batch_id, book, journal, result, edited_from)

    def metadata_update(
        self, p: Proposal, edited_from: Classification | None = None
    ) -> MetadataUpdate | None:
        """``edited_from``: the classification before an explicit correction in the library tab:
        the language is then replaced and the genre subject it replaces is removed."""
        if p.classification is None:
            return None
        upd = MetadataUpdate.from_classification(p.classification, self.taxonomy, self.config)
        if edited_from is not None:
            c = p.classification
            upd.replace_language = bool(c.language) and c.language != edited_from.language
            if (edited_from.book_type, edited_from.genre) != (c.book_type, c.genre):
                old = self.taxonomy.genre_label(
                    edited_from.book_type, edited_from.genre
                ) or self.taxonomy.type_label(edited_from.book_type)
                upd.remove_subjects = [old] if old else []
        return upd

    def _write_metadata(
        self,
        p: Proposal,
        batch_id: int,
        book: BookFile | None,
        journal: JsonlJournal | None,
        result: ApplyResult,
        edited_from: Classification | None = None,
    ) -> None:
        """Correct the metadata inside the organised file. A failure never undoes the move."""
        path = p.destination_path
        upd = self.metadata_update(p, edited_from)
        if path is None or upd is None or book is None or not book.is_valid:
            return
        op_id = self.db.add_operation(batch_id, "metadata", path, path, p.sha256, os.path.getsize(path))
        try:
            res = write_metadata(path, book.metadata, upd)
        except MetadataWriteSkipped as e:
            self.db.update_operation(op_id, "skipped", str(e))
            log.info("Metadata left as is: %s (%s)", os.path.basename(path), e)
            return
        except (FileOperationError, OSError, ValueError) as e:
            self.db.update_operation(op_id, "failed", str(e))
            result.metadata_failed += 1
            log.warning("Metadata not written, file unchanged: %s (%s)", os.path.basename(path), e)
            return
        if res is None:
            self.db.update_operation(op_id, "skipped", "déjà correctes")
            return
        self.db.save_metadata_backup(op_id, res.format, res.backup, res.backup_name, res.original_size,
                                     res.original_sha, res.new_sha)  # fmt: skip
        if journal:
            journal.write(
                op_id=op_id, op="metadata", status="done", path=path, format=res.format,
                backup_name=res.backup_name, backup_b64=base64.b64encode(res.backup).decode(),
                original_size=res.original_size, original_sha=res.original_sha, new_sha=res.new_sha,
            )  # fmt: skip
        self.db.update_operation(op_id, "done")
        # The file has a new hash: keep its analysis and its fresh metadata in the cache.
        st = os.stat(path)
        self.db.upsert_file(path, res.new_sha, st.st_size, st.st_mtime_ns)
        try:
            self.db.save_metadata(res.new_sha, read_metadata(path), None, EXTRACTOR_VERSION)
            self.db.clone_book(p.sha256, res.new_sha)
        except Exception as e:  # cache only
            log.debug("Cache update after metadata write failed: %s", e)
        result.metadata_written += 1
        log.info("Metadata written (%s): %s", ", ".join(res.changed), os.path.basename(path))

    # ------------------------------------------------------------------ library tab
    def load_library(
        self, root: str, progress: ProgressCallback | None = None, cancel: CancelToken | None = None
    ) -> LibraryState:
        """Read the organised library (cached analyses: fast) without touching the Organisation tab."""
        analysis = self.analyze(root, progress, cancel, remember=False)
        return LibraryState(root, analysis, self.build_plan(analysis, root, root))

    def edit_library(
        self,
        state: LibraryState,
        edits: dict[str, dict[str, Any]],
        renames: list[tuple[str, str]] | None = None,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> EditResult:
        """Apply corrections made in the library: the metadata are written into the files and the
        books (and only the books whose place depends on the change, e.g. the other volumes of a
        series or the other books of a renamed author) are moved to where the rules now put them.
        One journaled batch: everything can be undone."""
        progress = safe_progress(progress)
        root = state.root
        analysis = state.analysis
        before = {p.source_path: p for p in self.build_plan(analysis, root, root).proposals}
        engine = self.engine()
        for current, new in renames or []:
            self.rename_author(current, new, analysis)
        for sha, ov in edits.items():
            merged = {**self.db.get_overrides(sha), **ov}
            self.db.set_overrides(sha, merged)
            base = self.db.get_classification(sha) or analysis.classifications.get(sha)
            if base is not None:
                analysis.classifications[sha] = engine.apply_overrides(base, merged)
        after = self.build_plan(analysis, root, root)

        todo: list[tuple[Proposal, Classification | None]] = []
        for p in after.proposals:
            b = before.get(p.source_path)
            if p.error or p.classification is None or b is None:
                continue
            if p.sha256 in edits:
                todo.append((p, b.classification))
            elif p.action == ProposalAction.MOVE and b.action == ProposalAction.NONE:
                todo.append((p, None))  # moved because of the change (series, author renamed...)
            elif b.classification and b.classification.authors != p.classification.authors and renames:
                todo.append((p, b.classification))  # author renamed: written in the file
        out = EditResult(ApplyResult(batch_id=None))
        if not todo:
            state.plan = after
            return out
        batch_id = self.db.create_batch(
            "edit", f"Bibliothèque : {len(todo)} livre(s) modifié(s)", root, root, "move"
        )
        out.apply.batch_id = batch_id
        journal = JsonlJournal(root, batch_id) if self.config.safety.create_backup_log else None
        books = {b.path: b for b in analysis.books}
        left: list[str] = []
        log.info("Library edit: %d book(s) (batch %d)", len(todo), batch_id)
        try:
            for i, (p, edited_from) in enumerate(todo, 1):
                if cancel and cancel.cancelled:
                    out.apply.skipped += len(todo) - i + 1
                    break
                progress(i - 1, len(todo), os.path.basename(p.source_path))
                book = books.get(p.source_path)
                if p.action == ProposalAction.MOVE and p.destination_path:
                    done = out.apply.done
                    self._apply_one(p, batch_id, book, journal, out.apply, root, copy_only=False,
                                    write_meta=True, edited_from=edited_from)  # fmt: skip
                    if out.apply.done > done:
                        out.moved.append((p.source_path, p.destination_path))
                        left.append(os.path.dirname(p.source_path))
                else:  # stays where it is (or a duplicate): metadata only
                    in_place = dataclasses.replace(
                        p, action=ProposalAction.NONE, destination_path=p.source_path
                    )
                    written = out.apply.metadata_written
                    self._write_metadata(in_place, batch_id, book, journal, out.apply, edited_from)
                    out.metadata_only += out.apply.metadata_written - written
            progress(len(todo), len(todo), "Terminé")
        finally:
            if journal:
                journal.close()
            ok = out.apply.failed == 0 and out.apply.skipped == 0 and out.apply.metadata_failed == 0
            self.db.set_batch_status(batch_id, "applied" if ok else "partial")
        # Folders emptied by the moves (old author / genre folders): removed if empty, never the root.
        dirs: list[str] = []
        for d in left:
            while d and norm(d) != norm(root) and norm(d).startswith(norm(root)):
                dirs.append(d)
                d = os.path.dirname(d)
        remove_empty_dirs(dirs)
        log.info("Library edit: %d moved, %d corrected in place, %d failed",
                 len(out.moved), out.metadata_only, out.apply.failed)  # fmt: skip
        return out

    # ------------------------------------------------------------------ undo
    def undo(self, batch_id: int | None = None, progress: ProgressCallback | None = None) -> UndoResult:
        progress = safe_progress(progress)
        batch = self.db.get_batch(batch_id) if batch_id else self.db.last_undoable_batch()
        if batch is None:
            raise LibrarianError("Aucune organisation à annuler")
        if batch["status"] not in ("applied", "partial"):
            raise LibrarianError(f"Ce lot ne peut pas être annulé (statut : {batch['status']})")
        bid = int(batch["id"])
        ops = [o for o in self.db.batch_operations(bid) if o.status == "done"]
        result = UndoResult(batch_id=bid)
        undo_batch = self.db.create_batch(
            "undo", f"Annulation du lot {bid}", batch["destination"], batch["source"]
        )
        log.info("Undoing batch %d (%d operations)", bid, len(ops))
        restored_meta: set[str] = set()
        for i, o in enumerate(reversed(ops), 1):
            progress(i - 1, len(ops), os.path.basename(o.dst))
            if o.op == "metadata":  # always undone before the move of the same file (reverse order)
                try:
                    self._undo_metadata(o)
                    restored_meta.add(o.dst)
                    self.db.update_operation(o.id, "undone")  # type: ignore[arg-type]
                except (FileOperationError, OSError) as e:
                    result.failed += 1
                    result.errors.append((o.dst, f"métadonnées non restaurées : {e}"))
                    log.error("Metadata undo failed for %s: %s", o.dst, e)
                continue
            try:
                if o.op == "move":
                    self._undo_move(o.src, o.dst, None if o.dst in restored_meta else o.size)
                    self.db.mark_file_moved(o.dst, o.src)
                else:  # copy: the copy is moved aside (never deleted), the original was never touched
                    self._undo_copy(o.src, o.dst, o.sha256, batch["destination"], bid)
                self.db.update_operation(o.id, "undone")  # type: ignore[arg-type]
                self.db.add_operation(undo_batch, "restore", o.dst, o.src, o.sha256, o.size)
                result.restored += 1
            except (FileOperationError, OSError) as e:
                result.failed += 1
                result.errors.append((o.dst, str(e)))
                log.error("Undo failed for %s: %s", o.dst, e)
        remove_empty_dirs(self.db.created_dirs(bid))
        self.db.set_batch_status(bid, "undone" if result.failed == 0 else "partial")
        self.db.set_batch_status(undo_batch, "applied" if result.failed == 0 else "partial")
        progress(len(ops), len(ops), "Annulation terminée")
        log.info("Undo of batch %d: %d restored, %d failed", bid, result.restored, result.failed)
        return result

    def _undo_metadata(self, o: Any) -> None:
        row = self.db.get_metadata_backup(o.id)
        if row is None:
            raise FileOperationError("sauvegarde des métadonnées introuvable")
        restore_metadata(o.dst, row["format"], bytes(row["backup"] or b""), row["backup_name"] or "",
                         int(row["original_size"]), row["original_sha"], row["new_sha"])  # fmt: skip
        st = os.stat(o.dst)
        restored_sha = sha256_file(o.dst)
        self.db.upsert_file(o.dst, restored_sha, st.st_size, st.st_mtime_ns)
        if restored_sha != o.sha256 and o.sha256:  # EPUB: same content, new archive bytes
            try:
                self.db.save_metadata(restored_sha, read_metadata(o.dst), None, EXTRACTOR_VERSION)
                self.db.clone_book(o.sha256, restored_sha)
            except Exception as e:  # cache only
                log.debug("Cache update after metadata restore failed: %s", e)
        log.info("Metadata restored: %s", os.path.basename(o.dst))

    @staticmethod
    def _undo_move(original: str, current: str, size: int | None) -> None:
        if not os.path.isfile(current):
            raise FileOperationError(f"Fichier introuvable à l'emplacement organisé : {current}")
        if size is not None and os.path.getsize(current) != size:
            raise FileOperationError(f"Le fichier a été modifié depuis l'organisation : {current}")
        safe_move(current, original)

    @staticmethod
    def _undo_copy(original: str, copy: str, sha: str | None, library: str, bid: int) -> None:
        if not os.path.isfile(copy):
            return
        if os.path.isfile(original) and sha and sha256_file(original) == sha:
            aside = os.path.join(library, INTERNAL_DIR, "undo", f"batch-{bid:05d}", os.path.basename(copy))
            safe_move(copy, aside)
        else:
            raise FileOperationError("L'original a disparu : la copie est conservée")

    # ------------------------------------------------------------------ history / recovery
    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.list_batches(limit)]

    def recover_interrupted(self) -> int:
        """After a crash, settle 'pending' operations by looking at the disk (nothing is moved)."""
        fixed = 0
        for o in self.db.pending_operations():
            src_ok, dst_ok = os.path.isfile(o.src), os.path.isfile(o.dst)
            if dst_ok and not src_ok:
                self.db.update_operation(o.id, "done", "récupéré après interruption")  # type: ignore[arg-type]
            elif src_ok and not dst_ok:
                self.db.update_operation(o.id, "failed", "interrompu avant le déplacement")  # type: ignore[arg-type]
            elif src_ok and dst_ok:
                status = "done" if o.op == "copy" else "failed"
                self.db.update_operation(o.id, status, "interrompu : les deux fichiers existent, vérifiez")  # type: ignore[arg-type]
            else:
                self.db.update_operation(o.id, "failed", "fichiers introuvables après interruption")  # type: ignore[arg-type]
                log.error("Interrupted operation, files not found: %s -> %s", o.src, o.dst)
            fixed += 1
        for b in self.db.list_batches(20):
            if b["status"] == "running":
                self.db.set_batch_status(b["id"], "partial")
        if fixed:
            log.warning("%d interrupted operation(s) recovered from the journal", fixed)
        return fixed


def decision_key(p: Proposal) -> str:
    return f"{p.sha256}:{p.action.value}"


def speed_summary(stats: dict[str, float]) -> str:
    """ "412 livres analysés par le LLM (9.4 s en moyenne) · 35 repris d'un autre fichier · 2 000 en cache"."""
    parts = []
    books = int(stats.get("llm_books", 0))
    if books:
        avg = stats.get("llm_seconds", 0.0) / books
        parts.append(f"{books} livre(s) analysé(s) par le LLM ({avg:.1f} s en moyenne)")
    if stats.get("sibling_reuse"):
        parts.append(f"{int(stats['sibling_reuse'])} repris d'un autre fichier du même livre")
    if stats.get("skipped_llm"):
        parts.append(f"{int(stats['skipped_llm'])} classé(s) sans LLM")
    if stats.get("cached"):
        parts.append(f"{int(stats['cached'])} déjà analysé(s)")
    return " · ".join(parts)


def proposals_summary(plan: Plan) -> dict[str, int]:
    return plan.stats()


__all__ = ["LibraryService", "AnalysisResult", "Plan", "ProposalAction", "norm"]
