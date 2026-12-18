"""Behavior at the public boundary, using independently specified fixtures."""

import shutil
import tempfile
import unittest
from pathlib import Path

from app.core.config import Settings
from app.core.runtime import build_runtime
from app.storage.database import SQLiteIndexStore
from benchmarks.fixtures.repository import SCENARIOS, create, git, mutate


class StructuralCases(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.runtime = build_runtime(
            Settings(
                _env_file=None,
                data_dir=self.base / "indexes",
                allowed_roots=[self.base],
            )
        )

    def test_scenario_repositories(self):
        for name, case in SCENARIOS.items():
            with self.subTest(name=name):
                root = create(self.base / name, case["fixture"])
                self.assertEqual(git(root, "status", "--porcelain"), "")
                for step in case["steps"]:
                    mutate(root, step)
                    if "request" in step:
                        self.assertTrue(step["expect"])
                if name == "staged":
                    self.assertIn("total - 4", git(root, "show", ":pricing.py"))
                    self.assertIn("total - 3", (root / "pricing.py").read_text())

    def test_oversized_exact_matches_retain_locations(self):
        for symbol in ["Big", "SQLiteIndexStore"]:
            with self.subTest(symbol=symbol):
                root = create(self.base / symbol, "large")
                if symbol == "SQLiteIndexStore":
                    shutil.copyfile("app/storage/database.py", root / "big.py")
                report = self.runtime.index_repository(root)
                self.assertGreater(report.symbol_count, 0)
                result = self.runtime.search_code(
                    root, symbol, mode="exact", max_snippet_chars=128
                )
                (hit,) = result.ranked_results
                self.assertTrue(hit.snippet_truncated)
                self.assertEqual(hit.file_path, "big.py")
                self.assertIn("class " + symbol, hit.snippet)
                self.assertGreater(hit.end_line, hit.start_line)

    def calls(self, fixture):
        root = create(self.base / fixture, fixture)
        report = self.runtime.index_repository(root)
        store = SQLiteIndexStore(report.database_path)
        with store.reader() as reader:
            calls = set()
            for path in reader.manifest():
                for node in reader.declarations(path):
                    for neighbor in reader.neighbors(
                        node.id, ("calls",), "outgoing", 20
                    ):
                        calls.add(
                            (
                                node.qualified_name,
                                neighbor.node.qualified_name,
                                neighbor.edge.line,
                            )
                        )
            return calls

    def test_receiver_call_is_inferred_and_dynamic_is_not_guessed(self):
        calls = self.calls("receiver")
        self.assertIn(
            ("runtime.Runtime.run", "services.IndexService.index_repository", 8), calls
        )
        self.assertFalse(any(source == "runtime.dynamic" for source, _, _ in calls))

    def test_indirect_test_path(self):
        self.assertEqual(
            self.calls("python"),
            {
                ("tests.test_checkout.test_total", "checkout.checkout", 5),
                ("checkout.checkout", "pricing.discount", 4),
            },
        )

    def test_rename_marks_old_index_stale(self):
        root = create(self.base / "repo", "python")
        self.runtime.index_repository(root)
        (root / "pricing.py").rename(root / "renamed.py")
        self.assertEqual(self.runtime.get_index_status(root).status, "stale")
        self.runtime.index_repository(root)
        result = self.runtime.search_code(root, "discount", mode="exact")
        self.assertEqual(
            {hit.file_path for hit in result.ranked_results},
            {"display.py", "renamed.py"},
        )
