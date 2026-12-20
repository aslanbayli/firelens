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
            data = json.loads(page.split('id="graph-data">')[1].split("</script>")[0])
            names = {node["id"]: node["name"] for node in data["nodes"]}
            calls = [
                (names[e["source"]], names[e["target"]], e["line"], e["confidence"])
                for e in data["edges"] if e["kind"] == "calls"
            ]
            self.assertIn(("checkout.checkout", "pricing.discount", 4, "explicit"), calls)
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
            write_graph({"project": label, "nodes": [], "edges": []}, base, str(path))
            self.assertNotIn(label, path.read_text())
            with self.assertRaises(FileExistsError):
                write_graph({}, base, str(path))
