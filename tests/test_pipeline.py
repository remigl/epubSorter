"""End to end: scan -> analyze (mock local LLM) -> preview -> organise -> undo, on synthetic EPUBs."""

import json
import os
import shutil
import zipfile

import pytest
from conftest import smart_responder

from epub_librarian.cli import main as cli_main
from epub_librarian.config.settings import AppConfig, load_config, save_config
from epub_librarian.core.models import ProposalAction
from epub_librarian.core.services import LibraryService
from epub_librarian.database.db import Database
from epub_librarian.demo import make_demo_library
from epub_librarian.filesystem.hashing import sha256_file
from epub_librarian.filesystem.journal import read_journal
from epub_librarian.formats import read_metadata
from epub_librarian.llm.mock import MockProvider, UnavailableProvider


def _snapshot(root):
    out = {}
    for d, _, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            if ".epub-librarian" not in p:
                out[os.path.relpath(p, root)] = sha256_file(p)
    return out


def _content(root, with_opf=True):
    """What a reader sees: EPUB = every entry's CRC (optionally without the OPF), other files = bytes."""
    out = {}
    for d, _, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            if ".epub-librarian" in p:
                continue
            key = os.path.relpath(p, root)
            try:
                with zipfile.ZipFile(p) as z:
                    out[key] = tuple(sorted((i.filename, i.CRC) for i in z.infolist()
                                            if with_opf or not i.filename.endswith(".opf")))  # fmt: skip
            except zipfile.BadZipFile:
                out[key] = sha256_file(p)
    return out


@pytest.fixture
def library(tmp_path):
    src = tmp_path / "Livres"
    make_demo_library(src)
    return src, tmp_path / "Bibliotheque"


@pytest.fixture
def service(tmp_path):
    db = Database(tmp_path / "app.sqlite3")
    return LibraryService(AppConfig(), db, MockProvider(smart_responder))


def test_full_cycle_never_loses_a_book(library, service):
    src, dst = library
    before = _snapshot(src)
    content_before = _content(src)
    epub_before = sorted(str(v) for k, v in _content(src, with_opf=False).items() if k.endswith(".epub"))
    plan = service.preview(str(src), str(dst))
    stats = plan.stats()
    assert stats["total"] == 26 and stats["errors"] == 2
    assert stats["high"] >= 12

    by_name = {os.path.basename(p.source_path): p for p in plan.proposals}
    p = by_name["Tolkien - LOTR.epub"]
    assert p.destination_path.endswith(
        os.path.join(
            "Imaginaire",
            "J.R.R. Tolkien",
            "La Communauté de l'Anneau.epub",
        )
    )
    assert by_name["9782070360536.epub"].folder_parts == ["Imaginaire", "Isaac Asimov"]
    assert by_name["Fondation (copie).epub"].action == ProposalAction.DUPLICATE
    # "Fiodor Dostoïevski" and "Fyodor Dostoevsky": one author folder
    assert by_name["Crime et Châtiment.epub"].folder_parts == by_name["Karamazov.epub"].folder_parts
    assert by_name["Karamazov.epub"].folder_parts == ["Littérature", "Fiodor Dostoïevski"]
    assert by_name["corrompu.epub"].action == ProposalAction.SKIP
    assert by_name["sans_titre.epub"].action == ProposalAction.UNSORTED

    # nothing touched by the preview
    assert _snapshot(src) == before and not dst.exists()

    for q in plan.proposals:
        if q.will_change:
            q.selected = True
    res = service.apply_plan(plan)
    assert res.failed == 0 and res.done == len(plan.selected_changes())

    # Same books: EPUB content identical (only the OPF metadata changed), PDF = original + appended update.
    epub_after = sorted(
        str(v)
        for k, v in {**_content(src, False), **{f"L/{k}": v for k, v in _content(dst, False).items()}}.items()
        if k.endswith(".epub")
    )
    assert epub_before == epub_after
    pdfs_after = [p for p in dst.rglob("*.pdf")] + [p for p in src.rglob("*.pdf")]
    assert len(pdfs_after) == len([k for k in before if k.endswith(".pdf")])
    assert res.metadata_written >= 10
    tolkien = next(dst.rglob("La Communauté de l'Anneau.epub"))
    m = read_metadata(str(tolkien))
    assert m.title == "La Communauté de l'Anneau" and m.authors == ["J.R.R. Tolkien"]
    assert m.series == "Le Seigneur des Anneaux" and m.series_index == 1.0 and "Fantasy" in m.subjects
    dosto = next(dst.rglob("Les Frères Karamazov.epub"))
    assert read_metadata(str(dosto)).authors == ["Fiodor Dostoïevski"]  # unified spelling written
    monte = next(dst.rglob("Le Comte de Monte-Cristo.pdf"))
    assert read_metadata(str(monte)).authors == ["Alexandre Dumas"]
    assert (dst / "Doublons").exists() and (dst / "A Trier").exists()
    journal = dst / ".epub-librarian" / "journal" / f"batch-{res.batch_id:05d}.jsonl"
    records = read_journal(str(journal))
    assert sum(1 for r in records if r.get("status") == "done" and r.get("op") != "metadata") == res.done
    assert (
        sum(1 for r in records if r.get("op") == "metadata" and r.get("backup_b64") is not None)
        == res.metadata_written
    )

    undo = service.undo()
    assert undo.failed == 0 and undo.restored == res.done
    # PDF byte for byte; EPUB: every entry identical, OPF included (original metadata back)
    assert _content(src) == content_before
    assert {k: v for k, v in _snapshot(src).items() if not k.endswith(".epub")} == {
        k: v for k, v in before.items() if not k.endswith(".epub")
    }
    assert not [f for f in _snapshot(dst)]  # library folders emptied and removed
    assert service.history()[0]["kind"] == "undo"


def test_second_run_uses_cache(library, tmp_path):
    src, dst = library
    llm = MockProvider(smart_responder)
    db = Database(tmp_path / "cache.sqlite3")
    LibraryService(AppConfig(), db, llm).analyze(str(src))
    n = len(llm.calls)
    assert n > 0
    res = LibraryService(AppConfig(), db, llm).analyze(str(src))
    assert len(llm.calls) == n and res.scan.reused == len(res.scan.books)


def test_llm_down_everything_still_works(library, tmp_path):
    src, dst = library
    svc = LibraryService(AppConfig(), Database(tmp_path / "x.sqlite3"), UnavailableProvider())
    res = svc.analyze(str(src))
    assert res.llm_disabled_reason
    plan = svc.build_plan(res, str(dst), str(src))
    assert plan.stats()["total"] == 26


def test_overrides_persist(library, service, tmp_path):
    src, dst = library
    res = service.analyze(str(src))
    book = next(b for b in res.books if b.filename == "polar.epub")
    service.set_overrides(book.sha256, {"genre": "thriller"})
    plan = service.build_plan(service.last_analysis, str(dst), str(src))
    p = next(p for p in plan.proposals if p.source_path == book.path)
    assert "Policier & Thriller" in p.folder_parts
    assert p.classification.genre == "thriller"  # the fine genre is kept (metadata, interface)
    res2 = LibraryService(AppConfig(), service.db, MockProvider(smart_responder)).analyze(str(src))
    assert res2.classifications[book.sha256].genre == "thriller"


def test_interrupted_batch_is_recovered(library, tmp_path):
    src, dst = library
    db = Database(tmp_path / "r.sqlite3")
    bid = db.create_batch("organize", "test", str(src), str(dst), "move")
    f = next(iter(src.glob("*.epub")))
    target = dst / "x.epub"
    target.parent.mkdir(parents=True)
    op = db.add_operation(bid, "move", str(f), str(target), sha256_file(f), f.stat().st_size)
    shutil.move(str(f), str(target))  # crash right after the move, before the journal update
    svc = LibraryService(AppConfig(), db, None)  # recovery at start-up
    assert db.batch_operations(bid)[0].status == "done"
    assert db.get_batch(bid)["status"] == "partial"
    svc.undo(bid)
    assert f.exists() and not target.exists()
    assert op


def test_undo_refuses_modified_file(library, service):
    src, dst = library
    plan = service.preview(str(src), str(dst))
    res = service.apply_plan(plan)
    moved = next(o for o in service.db.batch_operations(res.batch_id) if o.status == "done")
    with open(moved.dst, "ab") as fh:
        fh.write(b"modified by the user")
    undo = service.undo()
    assert undo.failed >= 1 and os.path.exists(moved.dst)


def test_copy_mode_and_undo(library, tmp_path):
    src, dst = library
    cfg = AppConfig()
    cfg.organization.mode = "copy"
    svc = LibraryService(cfg, Database(tmp_path / "c.sqlite3"), MockProvider(smart_responder))
    before = _snapshot(src)
    res = svc.apply_plan(svc.preview(str(src), str(dst)))
    assert res.done > 0 and _snapshot(src) == before
    svc.undo()
    assert _snapshot(src) == before
    assert not _snapshot(dst)  # copies moved aside into .epub-librarian/undo, never deleted
    assert any((dst / ".epub-librarian" / "undo").rglob("*.epub"))


# ---------------------------------------------------------------- CLI (same engine)
def test_cli_end_to_end(library, tmp_path, capsys, monkeypatch):
    src, dst = library
    cfgp = tmp_path / "cfg.yaml"
    cfg = AppConfig()
    cfg.llm.provider = "none"
    save_config(cfg, cfgp)
    base = ["--config", str(cfgp), "--db", str(tmp_path / "cli.sqlite3"), "-q"]
    assert cli_main([*base, "scan", str(src)]) == 0
    assert "groupe(s) de doublons exacts" in capsys.readouterr().out
    assert cli_main([*base, "analyze", str(src), "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 26
    assert (
        cli_main(
            [*base, "preview", str(src), "-d", str(dst), "--format", "json", "-o", str(tmp_path / "p.json")]
        )
        == 0
    )
    assert json.loads((tmp_path / "p.json").read_text())["stats"]["total"] == 26
    assert not dst.exists()
    # organise without --yes in a non interactive shell is refused
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert cli_main([*base, "organize", str(src), "-d", str(dst), "--include-review"]) == 1
    assert not dst.exists()
    assert cli_main([*base, "organize", str(src), "-d", str(dst), "--include-review", "--yes"]) == 0
    assert dst.exists()
    capsys.readouterr()
    assert cli_main([*base, "history"]) == 0
    assert "organize" in capsys.readouterr().out
    assert cli_main([*base, "undo", "--yes"]) == 0
    assert not _snapshot(dst)


def test_cli_config(tmp_path, capsys):
    p = tmp_path / "c.yaml"
    assert cli_main(["--config", str(p), "config", "init"]) == 0
    assert cli_main(["--config", str(p), "config", "set", "confidence.automatic", "0.85"]) == 0
    assert load_config(p).confidence.automatic == 0.85
    assert cli_main(["--config", str(p), "config", "set", "nope.key", "1"]) == 1
    assert cli_main(["--config", str(p), "config", "set", "safety.never_delete", "false"]) == 0
    assert load_config(p).safety.never_delete is True  # cannot be disabled


def test_broken_config_falls_back_to_defaults(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text("library: [unclosed")
    assert load_config(p).confidence.automatic == 0.9


def test_closing_and_reinstalling_keeps_everything(library, tmp_path):
    """The analysis, the corrections and the checked / unchecked boxes live in the user's data
    folder (%APPDATA%\\EPUBLibrarian), not in the program folder: nothing is analysed again."""
    src, dst = library
    llm = MockProvider(smart_responder)
    db_path = tmp_path / "appdata" / "library.sqlite3"
    svc = LibraryService(AppConfig(), Database(db_path), llm)
    plan = svc.preview(str(src), str(dst))
    calls = len(llm.calls)
    high = next(p for p in plan.proposals if p.level.value == "high" and p.selected)
    low = next(p for p in plan.proposals if p.action == ProposalAction.UNSORTED)
    high.selected = False  # the user unchecks a book...
    svc.save_decisions([high])
    svc.set_overrides(low.sha256, {"title": "Livre identifié", "authors": ["Jean Dupont"], "book_type": "fiction",
                                   "genre": "crime", "series": None, "series_number": None})  # fmt: skip
    svc.db.close()

    # ... closes the application, reinstalls it, starts it again (same data folder)
    svc2 = LibraryService(AppConfig(), Database(db_path), llm)
    plan2 = svc2.preview(str(src), str(dst))
    assert len(llm.calls) == calls  # no new LLM call
    by_path = plan2.by_path()
    assert by_path[high.source_path].selected is False  # decision kept
    assert by_path[low.source_path].action == ProposalAction.MOVE  # correction kept
    assert by_path[low.source_path].folder_parts == ["Policier & Thriller", "Jean Dupont"]
