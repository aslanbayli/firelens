import io
import json
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from mcp import StdioServerParameters, stdio_client
from mcp.client import Client

from app import __version__
from app.core.config import Settings
from app.core.runtime import build_runtime
from app.interfaces.cli import run
from benchmarks.fixtures.repository import create


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root = create(base / "source", "python")
        self.runtime = build_runtime(
            Settings(data_dir=base / "data", allowed_roots=[self.root])
        )

    def cli(self, *args):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = run(list(map(str, args)), self.runtime)
        return code, output.getvalue(), errors.getvalue()

    def test_runtime_version_matches_project_metadata(self):
        self.assertEqual(
            __version__,
            tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"],
        )

    def test_status_index_search_and_list(self):
        self.assertEqual(
            json.loads(self.cli("status", self.root)[1])["status"], "missing"
        )
        code, stdout, stderr = self.cli("index", self.root)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout)["status"], "ready")
        self.assertIn("[graph]", stderr)
        self.assertEqual(len(json.loads(self.cli("list")[1])), 1)
        code, stdout, stderr = self.cli(
            "search", self.root, "discount", "--mode", "exact", "--path", "pricing.py"
        )
        self.assertEqual(stderr, "")
        self.assertEqual(
            json.loads(stdout)["ranked_results"][0]["file_path"], "pricing.py"
        )

    def test_retired_options_are_actionable_errors(self):
        for flag, option in [
            ("--mode", "semantic"),
            ("--mode", "hybrid_rrf"),
            ("--mode", "hybrid_weighted"),
            ("--backend", "mojo"),
        ]:
            with self.subTest(option=option):
                code, stdout, stderr = self.cli(
                    "search", self.root, "anything", flag, option
                )
                self.assertEqual((code, stdout), (2, ""))
                self.assertIn("FireLens 2 removed", stderr)
                self.assertIn("lexical", stderr)

    def test_failure_is_on_stderr(self):
        code, stdout, stderr = self.cli("status", self.root.parent)
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("not allowed", stderr)


class McpCompatibilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_stdio_administration(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            root = create(base / "source", "python")
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "app.interfaces.mcp_server"],
                env={
                    "FIRELENS_ALLOWED_ROOTS": str(root),
                    "FIRELENS_DATA_DIR": str(base / "data"),
                    "FIRELENS_MCP_PROFILE": "compat",
                },
            )
            progress = []

            async def receive(value, total, message):
                progress.append((value, message))

            async with Client(stdio_client(params), read_timeout_seconds=20) as client:
                tools = {tool.name: tool for tool in (await client.list_tools()).tools}
                for name in ("index_repository", "get_index_status", "search_code"):
                    self.assertIn(name, tools)
                    self.assertIsNotNone(tools[name].output_schema)
                args = {"repository_path": str(root)}
                missing = await client.call_tool("get_index_status", args)
                self.assertEqual(missing.structured_content["status"], "missing")
                indexed = await client.call_tool(
                    "index_repository", args, progress_callback=receive
                )
                self.assertEqual(indexed.structured_content["symbol_count"], 4)
                self.assertTrue(
                    any(message.startswith("graph:") for _, message in progress)
                )
                result = await client.call_tool(
                    "search_code", dict(args, query="pricing.discount")
                )
                self.assertEqual(result.structured_content["mode"], "exact")
                invalid = await client.call_tool(
                    "search_code", dict(args, query=".", top_k=0)
                )
                self.assertTrue(invalid.is_error)
