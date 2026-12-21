"""Generation lifecycle tests at the application boundary."""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core.cancellation import OperationCancelledError
from app.core.config import Settings
from app.core.context import ContextRequest
from app.core.runtime import build_runtime
from app.indexing.graph_provider import ProviderError
from app.storage.database import SQLiteIndexStore
from benchmarks.fixtures.repository import create


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root = create(base / "project", "python")
        self.settings = Settings(data_dir=base / "data", allowed_roots=[self.root])
        self.runtime = build_runtime(self.settings)
        self.file = self.root / "pricing.py"

    def test_current_generation_does_not_reconstruct_provider(self):
        self.assertEqual(self.runtime.get_index_status(self.root).status, "missing")
        first = self.runtime.index_repository(self.root)
        with patch.object(
            self.runtime.index_service.provider, "extract", side_effect=AssertionError
        ):
            self.assertEqual(self.runtime.get_index_status(self.root).status, "ready")
            events = []
            repeated = self.runtime.index_repository(self.root, events.append)
            self.assertEqual(repeated.generation, first.generation)
            self.assertFalse(repeated.refreshed)
            self.assertEqual(events[-1].stage, "ready")
            self.assertTrue(
                self.runtime.search_code(self.root, "pricing.discount").ranked_results
            )

    def test_content_change_with_identical_size_and_mtime(self):
        import os

        self.runtime.index_repository(self.root)
        before = self.file.stat()
        self.file.write_text(self.file.read_text().replace("- 5", "- 4"))
        os.utime(self.file, ns=(before.st_atime_ns, before.st_mtime_ns))
        status = self.runtime.get_index_status(self.root)
        self.assertEqual(status.status, "stale")
        self.assertEqual(status.changed_paths, ["pricing.py"])
        with self.assertRaisesRegex(ValueError, "stale"):
            self.runtime.search_code(self.root, "pricing.discount")
        updated = self.runtime.index_repository(self.root)
        self.assertEqual(updated.changed_file_count, 1)
        self.assertIn(
            "- 4",
            self.runtime.search_code(self.root, "pricing.discount")
            .ranked_results[0]
            .snippet,
        )

    def test_incomplete_cache_never_looks_current_and_context_can_repair_it(self):
        runtime = build_runtime(
            self.settings.model_copy(update={"graph_provider": "python"})
        )
        for damage in (
            "DELETE FROM metadata WHERE key='digest'",
            "DELETE FROM metadata WHERE key='symbol_terms'",
            "DROP TABLE symbol_terms",
            "DROP TABLE file_issues",
            "DROP TABLE blocks",
        ):
            with self.subTest(damage=damage):
                before = runtime.index_repository(self.root)
                db = sqlite3.connect(before.database_path)
                try:
                    with db:
                        db.execute(damage)
                finally:
                    db.close()
                self.assertEqual(runtime.get_index_status(self.root).status, "stale")
                restored = runtime.context(ContextRequest(symbol="pricing.discount"))
                self.assertIn("def discount(total):", restored.render())
                ready = runtime.get_index_status(self.root)
                self.assertEqual(ready.status, "ready")
                self.assertNotEqual(ready.generation, before.generation)

    def test_parse_failure_discards_old_symbols_but_keeps_current_text(self):
        self.runtime.index_repository(self.root)
        self.file.write_text("def discount(:\n    current_marker = 4\n")
        result = self.runtime.index_repository(self.root)
        self.assertIn("pricing.py", " ".join(result.warnings))
        self.assertEqual(
            self.runtime.search_code(
                self.root, "pricing.discount", "exact"
            ).ranked_results,
            [],
        )
        text = self.runtime.search_code(self.root, "current_marker", "lexical")
        self.assertIn("current_marker", text.ranked_results[0].snippet)
        self.assertNotIn("total - 5", text.ranked_results[0].snippet)

    def test_cancelled_promotion_is_not_published(self):
        initial = self.runtime.index_repository(self.root)
        old = Path(initial.database_path).read_bytes()
        self.file.write_text("def changed(): return 2\n")
        cancel = False

        def report(event):
            nonlocal cancel
            cancel = event.stage == "promote"

        with self.assertRaises(OperationCancelledError):
            self.runtime.index_repository(self.root, report, lambda: cancel)
        self.assertEqual(Path(initial.database_path).read_bytes(), old)

    def test_worker_crash_preserves_cache_and_allows_retry(self):
        first = self.runtime.index_repository(self.root)
        self.file.unlink()
        with patch.object(
            self.runtime.index_service.provider,
            "extract",
            side_effect=ProviderError("failed"),
        ):
            with self.assertRaises(ProviderError):
                self.runtime.index_repository(self.root)
        with SQLiteIndexStore(first.database_path).reader() as reader:
            self.assertEqual(reader.metadata["generation"], first.generation)
        result = self.runtime.index_repository(self.root)
        self.assertEqual(result.deleted_file_count, 1)
        self.assertNotEqual(first.generation, result.generation)

    def test_recheck_detects_changes_during_build(self):
        def mutate(event):
            if event.stage == "promote":
                self.file.write_text("def changed(): return 4")

        with self.assertRaisesRegex(RuntimeError, "changed during indexing"):
            self.runtime.index_repository(self.root, mutate)
        self.assertEqual(self.runtime.get_index_status(self.root).status, "missing")

    def test_progress_failure_after_commit_does_not_fail_indexing(self):
        def report(event):
            if event.stage == "ready":
                raise RuntimeError("late error")

        result = self.runtime.index_repository(self.root, report)
        self.assertEqual(result.status, "ready")

    def test_missing_package_uses_explicit_python_fallback(self):
        from importlib.metadata import PackageNotFoundError

        with patch(
            "app.indexing.indexer.importlib.metadata.version",
            side_effect=PackageNotFoundError,
        ):
            runtime = build_runtime(self.settings)
        result = runtime.index_repository(self.root)
        self.assertTrue(result.provider.startswith("python_ast"))
        self.assertIn("fallback", result.warnings[0])
        selected = build_runtime(
            self.settings.model_copy(update={"graph_provider": "python"})
        )
        self.assertEqual(selected.get_index_status(self.root).status, "stale")
        self.assertFalse(
            any("fallback" in w for w in selected.index_repository(self.root).warnings)
        )
        self.assertIn("fallback", runtime.index_repository(self.root).warnings[0])
        self.assertEqual(
            runtime.search_code(self.root, "pricing.discount")
            .ranked_results[0]
            .file_path,
            "pricing.py",
        )

    def test_repository_bounds_abort_before_extraction(self):
        for key in ("max_repository_files", "max_walk_entries", "max_repository_bytes"):
            runtime = build_runtime(self.settings.model_copy(update={key: 1}))
            with self.subTest(key=key), self.assertRaises(ValueError):
                runtime.index_repository(self.root)
