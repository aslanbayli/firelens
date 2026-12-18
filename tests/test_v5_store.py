import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app.core.cancellation import OperationCancelledError
from app.indexing.graph_provider import GraphBatch
from app.indexing.graphify_provider import GraphifyProvider
from app.indexing.snapshot import Limits, Snapshot, scan
from app.storage.database import IndexReader, SQLiteIndexStore, default_database_path
from app.storage.locking import DatabaseLockBusyError
from benchmarks.fixtures.repository import create


class GenerationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = create(self.base / "repo", "python")
        self.snapshot = scan(self.root, Limits())
        self.batch = GraphifyProvider().extract(self.snapshot.sources)
        self.db = default_database_path(self.root, self.base / "indexes")
        self.store = SQLiteIndexStore(self.db)

    def build(self, verify=None, cancel=None):
        with self.store.writer(cancel):
            return self.store.promote(
                self.root,
                self.snapshot,
                self.batch,
                "test",
                verify or (lambda: scan(self.root, Limits()).digest),
                cancel,
            )

    def test_read_only_missing_does_not_create_directories(self):
        with self.assertRaises(FileNotFoundError), self.store.reader():
            self.fail("opened absent index")
        self.assertFalse(self.db.parent.exists())

    def test_migration_leaves_legacy_database_untouched(self):
        old = self.db.parents[2] / self.db.parent.name / self.db.name
        old.parent.mkdir(parents=True)
        old.write_bytes(b"cached v4")
        meta = self.build()
        self.assertEqual(meta["format"], "5")
        self.assertEqual(old.read_bytes(), b"cached v4")
        self.assertEqual(self.db.stat().st_mode & 0o777, 0o600)
        with self.store.read_connection() as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema")}
            self.assertFalse(tables & {"embeddings", "vectors", "chunks"})
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM files")

    def test_cancellation_and_changes_before_promotion_preserve_generation(self):
        self.build()
        previous = self.db.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "changed during indexing"):
            self.build(verify=lambda: "another digest")

        cancelled = False

        def cancel_before_switch():
            nonlocal cancelled
            cancelled = True
            return self.snapshot.digest

        with self.assertRaises(OperationCancelledError):
            self.build(verify=cancel_before_switch, cancel=lambda: cancelled)
        with patch("app.storage.database.os.replace", side_effect=OSError("crash")):
            with self.assertRaisesRegex(OSError, "crash"):
                self.build()
        self.assertEqual(self.db.read_bytes(), previous)
        self.assertFalse(list(self.db.parent.glob(".build-*")))

    def test_writer_cannot_replace_while_reader_is_active(self):
        self.build()
        with self.store.reader() as reader:
            with self.assertRaises(OperationCancelledError):
                self.build(cancel=lambda: True)
            self.assertEqual(reader.manifest(), self.snapshot.manifest)
        with (
            self.store.writer(),
            self.assertRaises(DatabaseLockBusyError),
            self.store.reader(),
        ):
            self.fail("opened locked reader")

    def test_fts_missing_keeps_exact_and_incoming_edges(self):
        with patch(
            "app.storage.database.FTS",
            "CREATE VIRTUAL TABLE blocks USING missing_fts5()",
        ):
            self.assertFalse(self.build()["fts5"])
        with self.store.reader() as reader:
            (price,) = reader.exact("pricing.discount")
            self.assertEqual(price.end, 2)
            self.assertEqual(reader.text("total", None, 5), [])
            (caller,) = reader.neighbors(price.id, ("calls",), "incoming", 20)
            self.assertEqual(caller.edge.line, 4)
            self.assertEqual(caller.node.qualified_name, "checkout.checkout")
            (callee,) = reader.neighbors(caller.node.id, ("calls",), "outgoing", 20)
            self.assertEqual(callee.node.id, price.id)

    def test_fts_unavailable_after_cache_creation(self):
        self.build()
        with patch.object(IndexReader, "_can_read_fts", return_value=False):
            with self.store.reader() as reader:
                self.assertFalse(reader.metadata["fts5"])
                self.assertEqual(reader.text("total", None, 1), [])
                self.assertEqual(reader.exact("pricing.discount")[0].start, 1)
        with self.store.reader() as reader:
            self.assertTrue(reader.metadata["fts5"])
            self.assertTrue(reader.text("total", None, 1))

    def test_reject_linked_or_exposed_indexes_before_creating_locks(self):
        self.build()
        self.db.chmod(0o644)
        with self.assertRaises(OSError), self.store.reader():
            self.fail("Opened exposed index")
        self.db.chmod(0o600)
        other = self.base / "second.db"
        os.link(self.db, other)
        with self.assertRaises(OSError), self.store.writer():
            self.fail("Accepted hard link")
        other.unlink()
        alias = self.base / "alias"
        alias.symlink_to(self.db.parent, target_is_directory=True)
        linked = SQLiteIndexStore(alias / self.db.name)
        for method in (linked.reader, linked.writer):
            with self.assertRaises(OSError), method():
                self.fail("Followed linked directory")
        outside = SQLiteIndexStore(alias / "new" / "cache.db")
        with self.assertRaises(OSError), outside.writer():
            self.fail("Created cache outside the supplied directory")
        self.assertFalse((self.db.parent / "new").exists())

    def test_incremental_lexical_replacement_and_deletion(self):
        self.build()
        (self.root / "notes.rst").write_text("Guide\n=====\nPortable compatibility\n")
        (self.root / "pricing.py").write_text(
            "def calculate():\n    return 'nouveau'\n"
        )
        (self.root / "display.py").unlink()
        self.snapshot = scan(self.root, Limits())
        self.batch = GraphifyProvider().extract(self.snapshot.sources)
        self.build()
        with self.store.reader() as reader:
            self.assertEqual(reader.exact("discount"), [])
            self.assertEqual(reader.text("Save", None, 5), [])
            self.assertEqual(reader.text("compatibility", None, 5)[0].path, "notes.rst")
            self.assertEqual(reader.text("nouveau", "pricing.py", 5)[0].line, 2)
            self.assertEqual(reader.text("nouveau", "pricing", 5), [])
            self.assertEqual(reader.at("pricing.py", 2).name, "calculate")
            self.assertEqual(reader.manifest(), self.snapshot.manifest)

    def test_invalid_endpoints_abort_promotion(self):
        self.build()
        old = self.db.read_bytes()
        self.batch.nodes.clear()
        with self.assertRaises(sqlite3.IntegrityError):
            self.build()
        self.assertEqual(self.db.read_bytes(), old)

    def test_cached_asts_are_bound_to_current_source_hashes_and_ignore_corruption(self):
        self.batch = GraphifyProvider().extract(self.snapshot.sources, fragments={})
        self.build()
        with self.store.reader() as reader:
            self.assertEqual(
                reader.reusable_fragments(self.snapshot.manifest), self.batch.fragments
            )
            with self.assertRaises(OperationCancelledError):
                reader.reusable_fragments(self.snapshot.manifest, cancel=lambda: True)
            with patch("app.storage.database.MAX_CACHE", 1):
                self.assertEqual(reader.reusable_fragments(self.snapshot.manifest), {})
            subset = {
                "checkout.py": self.snapshot.manifest["checkout.py"],
                "pricing.py": "changed",
            }
            self.assertEqual(set(reader.reusable_fragments(subset)), {"checkout.py"})
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute(
                "UPDATE fragments SET data=x'00' WHERE path='checkout.py'"
            )
        with self.store.reader() as reader:
            self.assertEqual(reader.reusable_fragments(subset), {})
            self.assertTrue(reader.exact("discount"))

    def test_empty_generation(self):
        self.batch = GraphBatch("empty")
        self.snapshot = Snapshot.from_sources({})
        meta = self.build(verify=lambda: self.snapshot.digest)
        self.assertEqual(meta["nodes"], 0)
