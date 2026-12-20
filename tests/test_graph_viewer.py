import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from app.core.config import Settings
from app.core.runtime import build_runtime
from app.interfaces.cli import run
from app.interfaces.graph import write_graph
from benchmarks.fixtures.repository import create


class GraphViewerTests(unittest.TestCase):
    def test_export_follows_calls_and_refreshes(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = create(base / "repo", "python")
            runtime = build_runtime(
                Settings(data_dir=base / "data", allowed_roots=[root])
            )
            output = io.StringIO()
            with (
                contextlib.redirect_stdout(output),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(run(["graph", str(root)], runtime), 0)
            page = Path(output.getvalue().strip()).read_text()
            nodes = json.loads(page.split("const RAW_NODES = ")[1].split(";\n")[0])
            edges = json.loads(page.split("const RAW_EDGES = ")[1].split(";\n")[0])
            names = {node["id"]: node["label"] for node in nodes}
            calls = [
                (names[e["from"]], names[e["to"]], e["confidence"])
                for e in edges if e["label"] == "calls"
            ]
            self.assertIn(("checkout.checkout", "pricing.discount", "EXTRACTED"), calls)
            self.assertTrue(all(node["community_name"] for node in nodes))
            self.assertIn("pricing.py:1", {node["source_file"] for node in nodes})
            (root / "checkout.py").write_text("def changed(): pass\n")
            updated = runtime.graph(root)
            self.assertIn("checkout.changed", {n["name"] for n in updated["nodes"]})
            with self.assertRaises(ValueError):
                runtime.graph(base)

    def test_untrusted_labels_and_existing_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            path = base / "view.html"
            label = "</script><script>alert(1)</script>"
            node = {"id": "a", "name": label, "path": "a.py", "start": 1}
            graph = {"nodes": [node], "edges": []}
            write_graph(graph, base, str(path))
            self.assertNotIn(label, path.read_text())
            with self.assertRaises(FileExistsError):
                write_graph(graph, base, str(path))
