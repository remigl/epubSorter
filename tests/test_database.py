from epub_librarian.config.settings import AppConfig, load_config, save_config
from epub_librarian.core.models import Classification, EpubMetadata
from epub_librarian.database.db import Database


def test_schema_and_reopen(tmp_path):
    p = tmp_path / "db.sqlite3"
    db = Database(p)
    db.upsert_file("/a.epub", "h1", 10, 1)
    db.close()
    db = Database(p)
    assert db.get_file("/a.epub")["sha256"] == "h1"


def test_metadata_cache_versioned(db):
    db.save_metadata("h1", EpubMetadata(title="Dune", authors=["Frank Herbert"]), None, 1)
    meta, err = db.get_metadata("h1", 1)
    assert meta.title == "Dune" and err is None
    assert db.get_metadata("h1", 2) is None  # new extractor version -> re-extract


def test_classification_cache_key(db):
    db.save_metadata("h1", None, "broken", 1)
    db.save_classification("h1", Classification(title="X"), "key1")
    assert db.get_classification("h1", "key1").title == "X"
    assert db.get_classification("h1", "other") is None


def test_overrides_and_settings(db):
    db.save_metadata("h1", None, None, 1)
    db.set_overrides("h1", {"genre": "fantasy"})
    assert db.get_overrides("h1") == {"genre": "fantasy"} and db.all_overrides() == {
        "h1": {"genre": "fantasy"}
    }
    db.set_overrides("h1", None)
    assert db.get_overrides("h1") == {}
    db.set_setting("k", "v")
    assert db.get_setting("k") == "v" and db.get_setting("x", "d") == "d"


def test_journal(db):
    bid = db.create_batch("organize", "2 fichiers", "/src", "/lib", "move")
    op = db.add_operation(bid, "move", "/src/a.epub", "/lib/a.epub", "h1", 10)
    assert db.pending_operations()[0].id == op
    db.update_operation(op, "done")
    db.set_batch_status(bid, "applied")
    assert db.last_undoable_batch()["id"] == bid
    assert db.list_batches()[0]["done_count"] == 1
    db.add_created_dir(bid, "/lib/Fiction")
    assert db.created_dirs(bid) == ["/lib/Fiction"]


def test_authors_registry(db):
    db.register_authors(
        [
            ("Tolkien, J.R.R.", "tolkienjrr", "JRR Tolkien"),
            ("Tolkien, J.R.R.", "tolkienjrr", "J.R.R. Tolkien"),
        ]
    )
    assert "tolkien" in db.known_surnames()


def test_config_roundtrip(tmp_path):
    cfg = AppConfig()
    cfg.llm.model = "qwen2.5:7b"
    cfg.confidence.review = 0.95  # > automatic: clamped
    save_config(cfg, tmp_path / "c.yaml")
    loaded = load_config(tmp_path / "c.yaml")
    assert loaded.llm.model == "qwen2.5:7b"
    assert loaded.confidence.review <= loaded.confidence.automatic
    assert AppConfig.from_dict({"unknown": 1, "llm": {"concurrency": "999"}}).llm.concurrency == 16
