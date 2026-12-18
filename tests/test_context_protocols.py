"""Execute the specification on actual CLI and JSON-RPC stdio transports."""

import json
import os
import selectors
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.core.context import estimate
from benchmarks.fixtures.repository import SCENARIOS, create, mutate


class Protocols:
    def __init__(self, base: Path, *, reuse=False):
        self.env = dict(
            os.environ,
            FIRELENS_DATA_DIR=str(base / "indexes"),
            FIRELENS_ALLOWED_ROOTS=str(base),
            FIRELENS_MCP_PROFILE="compact",
            FIRELENS_REUSE=str(reuse).lower(),
        )
        self.server = subprocess.Popen(
            [sys.executable, "-m", "app.interfaces.mcp_server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=self.env,
            text=True,
        )
        self.sequence = 0
        self.rpc(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "structural-fixture", "version": "1"},
            },
        )
        self.rpc("notifications/initialized", {}, notification=True)

    def rpc(self, method, params, notification=False):
        request = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            self.sequence += 1
            request["id"] = self.sequence
        self.server.stdin.write(json.dumps(request) + "\n")
        self.server.stdin.flush()
        if notification:
            return None
        with selectors.DefaultSelector() as selector:
            selector.register(self.server.stdout, selectors.EVENT_READ)
            if not selector.select(30):
                raise TimeoutError("MCP did not answer")
        line = self.server.stdout.readline()
        result = json.loads(line)
        if result.get("id") != self.sequence or "result" not in result:
            raise AssertionError(result)
        return result["result"]

    def close(self):
        self.server.stdin.close()
        try:
            self.server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.server.kill()
            self.server.wait()
        self.server.stdout.close()

    def mcp(self, root, request):
        return self.rpc(
            "tools/call",
            {
                "name": "firelens_context",
                "arguments": dict(request, repository=str(root)),
            },
        )

    def cli(self, root, request, *, as_json=False):
        command = [
            sys.executable,
            "-m",
            "app.interfaces.cli",
            "context",
            "--repository",
            str(root),
        ]
        for name, value in request.items():
            command.append("--" + name.replace("_", "-"))
            if isinstance(value, list):
                command.append(",".join(value))
            elif value is not True:
                command.append(str(value))
        if as_json:
            command.append("--json")
        return subprocess.run(
            command, text=True, capture_output=True, env=self.env, timeout=30
        )


class ContextProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name).resolve()
        cls.tools = Protocols(cls.base)
        cls.addClassCleanup(cls.tools.close)

    def test_compact_discovery_and_mandatory_scope(self):
        tools = self.tools.rpc("tools/list", {})["tools"]
        self.assertEqual([tool["name"] for tool in tools], ["firelens_context"])
        self.assertNotIn("outputSchema", tools[0])
        invalid = self.tools.mcp(".", {"symbol": "discount"})
        self.assertTrue(invalid["isError"])

    def same_answer(self, root, request):
        cli = self.tools.cli(root, request)
        self.assertEqual(cli.returncode, 0, cli.stderr)
        mcp = self.tools.mcp(root, request)
        self.assertFalse(mcp["isError"], mcp)
        self.assertNotIn("structuredContent", mcp)
        (content,) = mcp["content"]
        self.assertEqual(content["type"], "text")
        self.assertEqual(content["text"] + "\n", cli.stdout)
        self.assertLessEqual(estimate(cli.stdout), request.get("budget", 1600))
        self.assertLessEqual(len(cli.stdout.encode()), 65536)
        self.assertNotIn("AST cache", cli.stdout)
        return content["text"]

    def test_structural_specification(self):
        cases = {
            "indirect-test": (
                [
                    "pricing.py:1-2",
                    "def discount(total):",
                    "caller checkout.py:4",
                    "tests/test_checkout.py:4-5",
                    "test_total → checkout.checkout → pricing.discount",
                    "inferred",
                ],
                ["display.discount"],
            ),
            "ambiguity": (
                ["ambiguous", "display.py:1-2", "pricing.py:1-2"],
                ["caller "],
            ),
            "direction": (
                ["callee pricing.py:1-2", "checkout.checkout → pricing.discount"],
                ["test_total"],
            ),
            "receiver": (
                ["caller runtime.py:8", "inferred"],
                ["Other.index_repository", "runtime.dynamic"],
            ),
            "typescript-reexport": (
                ["src/price.ts:1-3", "caller src/cart.ts:3"],
                ["src/other.ts"],
            ),
            "oversized": (["big.py:1-1601", "reduced"], ["method_799"]),
            "negative": (["no_match"], ["caller ", "test "]),
        }
        for name, (positive, negative) in cases.items():
            with self.subTest(scenario=name):
                scenario = SCENARIOS[name]
                root = create(self.base / name, scenario["fixture"])
                text = self.same_answer(root, scenario["steps"][0]["request"])
                for phrase in positive:
                    self.assertIn(phrase, text)
                for phrase in negative:
                    self.assertNotIn(phrase, text)
                if name == "indirect-test":
                    self.assertEqual(text.count("def discount("), 1)

    def test_no_access_oracle_for_traversal(self):
        root = create(self.base / "scope", "python")
        request = SCENARIOS["scope"]["steps"][0]["request"]
        sentinel = self.base / "outside.py"
        sentinel.write_text('print("PRIVATE_SENTINEL")')
        cli = self.tools.cli(root, request)
        denial = self.tools.mcp(root, request)
        sentinel.unlink()
        self.assertEqual(denial, self.tools.mcp(root, request))
        self.assertTrue(denial["isError"])
        self.assertNotIn("PRIVATE_SENTINEL", str(denial) + cli.stderr)
        self.assertEqual(cli.returncode, 2)
        self.assertEqual(cli.stdout, "")

    def test_fresh_after_compaction(self):
        case = SCENARIOS["compaction"]
        root = create(self.base / "compaction", case["fixture"])
        for step in case["steps"]:
            if "request" in step:
                answer = self.same_answer(root, step["request"])
                self.assertEqual(answer.count("return total - 5"), 1)

    def test_review_specification(self):
        for name in ("staged", "deleted"):
            scenario = SCENARIOS[name]
            root = create(self.base / name, scenario["fixture"])
            for step in scenario["steps"]:
                if "request" not in step:
                    mutate(root, step)
                    continue
                request = step["request"]
                with self.subTest(scenario=name, view=request["diff"]):
                    result = self.same_answer(root, request)
                    if name == "deleted":
                        self.assertIn(
                            "HEAD change pricing.py:1-2 pricing.discount deleted",
                            result,
                        )
                        self.assertIn("HEAD caller checkout.py:4", result)
                        self.assertNotIn("worktree change", result)
                    else:
                        included, excluded = (
                            (4, 3) if request["diff"] == "staged" else (3, 4)
                        )
                        self.assertIn("-    return total - 5", result)
                        self.assertIn(f"+    return total - {included}", result)
                        self.assertNotIn(f"total - {excluded}", result)
