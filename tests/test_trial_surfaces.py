"""Real stdio trial tools, exercised without starting a harness or a model."""

import os
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from benchmarks.fixtures.repository import create
from benchmarks.stdio import StdioClient

SERVER = Path(__file__).resolve().parents[1] / "benchmarks/trials/surface.py"


class TrialSurfaces(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = create(self.base / "sample", "python")

    def start(self, arm):
        env = {
            "PATH": os.defpath,
            "HOME": str(self.base),
            "TMPDIR": str(self.base),
            "FIRELENS_REUSE": "false" if arm == "D" else "true",
            "FIRELENS_MCP_PROFILE": "compat",
        }
        return closing(
            StdioClient(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    str(SERVER),
                    arm,
                    "--repository",
                    str(self.root),
                    "--data",
                    str(self.base / arm),
                ],
                env,
                cwd=self.root,
            )
        )

    def discover(self, client):
        (tool,) = client.rpc("tools/list", {})["tools"]
        self.assertNotIn("outputSchema", tool)
        return tool

    def invoke(self, client, name="firelens_context", **arguments):
        result = client.rpc("tools/call", {"name": name, "arguments": arguments})
        self.assertFalse(result["isError"], result)
        self.assertNotIn("structuredContent", result)
        return result["content"][0]["text"]

    def test_basic_has_direct_calls_and_expansion_without_presets_or_reuse(self):
        with self.start("B") as client:
            tool = self.discover(client)
            self.assertEqual(tool["name"], "firelens_context")
            fields = tool["inputSchema"]["properties"]
            self.assertTrue(
                {"task", "diff", "untracked", "delta_from"}.isdisjoint(fields)
            )
            text = self.invoke(client, symbol="pricing.discount")
            self.assertIn("caller checkout.py:4", text)
            self.assertNotIn("test_total", text)
            self.assertNotIn("receipt ", text)
            ref = text.split("]", 1)[0].split()[-1]
            self.assertIn(
                "return total - 5",
                self.invoke(client, ref=ref, detail="implementation"),
            )

    def test_c_and_d_share_the_production_schema_and_d_alone_issues_receipts(self):
        args = dict(symbol="pricing.discount", task="refactor", budget=800)
        with self.start("C") as client:
            tool = self.discover(client)
            full = self.invoke(client, **args)
            self.assertIn("test_total", full)
            self.assertNotIn("receipt ", full)
        with self.start("D") as client:
            self.assertEqual(tool, self.discover(client))
            text = self.invoke(client, **args)
            body, _, receipt = text.rpartition("\nreceipt ")
            self.assertEqual(full, body)
            self.assertIn("unchanged", self.invoke(client, **args, delta_from=receipt))
            self.assertIn("def discount(", self.invoke(client, **args))

    def test_g_uses_the_local_graph_and_replaces_it_on_an_edit(self):
        with self.start("G") as client:
            tool = self.discover(client)
            self.assertEqual(tool["name"], "graphify_query")
            text = self.invoke(client, "graphify_query", query="discount")
            self.assertIn("pricing.py", text)
            self.assertNotIn(str(self.base), text)
            self.assertEqual(
                text, self.invoke(client, "graphify_query", query="discount")
            )
            (self.root / "pricing.py").write_text(
                "def wholesale(total): return total\n"
            )
            changed = self.invoke(client, "graphify_query", query="wholesale")
            self.assertIn("wholesale", changed)
            self.assertIn("pricing.py", changed)
            self.assertNotIn(
                "pricing.py", self.invoke(client, "graphify_query", query="discount")
            )
        self.assertFalse((self.root / "graphify-out").exists())
        self.assertFalse(list(self.base.glob("firelens-control-*")))
