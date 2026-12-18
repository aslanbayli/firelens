import tempfile
import unittest
from pathlib import Path

from app.core.config import Settings
from app.core.runtime import build_runtime
from app.indexing.graph import PythonProvider
from app.storage.database import SQLiteIndexStore
from benchmarks.fixtures.repository import create
from tests.test_graphify_provider import inputs, links


class GraphRetrievalTests(unittest.TestCase):
    def test_fallback_preserves_alias_and_does_not_guess_dynamic_receiver(self):
        provider = PythonProvider()
        files = inputs("python")
        files["checkout.py"] = (
            b"from pricing import discount as price\ndef checkout(total):\n    return price(total)\n"
        )
        calls = links(provider.extract(files))
        self.assertIn(("checkout.checkout", "pricing.discount", 3, "inferred"), calls)
        self.assertFalse(
            any(
                source.endswith("dynamic")
                for source, *_ in links(provider.extract(inputs("receiver")))
            )
        )

    def test_fallback_tracks_bases_and_relative_imports(self):
        batch = PythonProvider().extract(
            {
                "app/base.py": b"class Parent: pass",
                "app/service.py": b"from .base import Parent\nclass Service(Parent): pass",
            }
        )
        self.assertTrue({"inherits", "imports"} <= {edge.kind for edge in batch.edges})

    def test_lookup_of_reverse_and_forward_adjacency_is_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = create(base / "repo", "python")
            runtime = build_runtime(
                Settings(data_dir=base / "data", allowed_roots=[root])
            )
            report = runtime.index_repository(root)
            with SQLiteIndexStore(report.database_path).reader() as reader:
                (node,) = reader.exact("checkout.checkout")
                (caller,) = reader.neighbors(node.id, ("calls",), "incoming", 1)
                (callee,) = reader.neighbors(node.id, ("calls",), "outgoing", 1)
                self.assertEqual(caller.node.name, "test_total")
                self.assertEqual(callee.node.qualified_name, "pricing.discount")
                self.assertEqual(callee.edge.line, 4)
