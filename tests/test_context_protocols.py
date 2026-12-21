"""Execute the specification on actual CLI and JSON-RPC stdio transports."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.core.context import estimate
from benchmarks.fixtures.repository import SCENARIOS, create, mutate
from benchmarks.stdio import StdioClient, context_flags


class Protocols(StdioClient):
    def __init__(self, base: Path, *, reuse=False):
        self.env = dict(
            os.environ,
            FIRELENS_DATA_DIR=str(base / "indexes"),
            FIRELENS_ALLOWED_ROOTS=str(base),
            FIRELENS_MCP_PROFILE="compact",
            FIRELENS_REUSE=str(reuse).lower(),
        )
        super().__init__([sys.executable, "-m", "app.interfaces.mcp_server"], self.env)

    def cli(self, root, request, *, as_json=False):
        command = [
            sys.executable,
            "-m",
            "app.interfaces.cli",
            "context",
            "--repository",
            str(root),
        ]
        command.extend(context_flags(request))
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

    def test_exact_occurrences_across_transports(self):
        root = create(self.base / "literal", "python")
        text = self.same_answer(root, {"literal": "discount", "path": "pricing.py"})
        self.assertIn("literal pricing.py:1", text)
        self.assertIn("1 def discount(total):", text)
        self.assertNotIn("checkout.py", text)

    def test_focused_expansion_across_transports(self):
        root = create(self.base / "focused", "python")
        cli = self.tools.cli(root, {"symbol": "pricing.discount"}, as_json=True)
        ref = json.loads(cli.stdout)["items"][0]["ref"]
        text = self.same_answer(
            root, {"ref": ref, "expand": "return_value", "budget": 300}
        )
        self.assertIn("2     return total - 5", text)
        self.assertNotIn("def discount", text)

    def test_queries_share_one_budget_across_transports(self):
        root = create(self.base / "batch", "python")
        request = {
            "queries": ["pricing.discount", "checkout.checkout", "missing_name"],
            "task": "understand",
            "budget": 1200,
        }
        text = self.same_answer(root, request)
        self.assertIn("Query 1\ndefinition pricing.py", text)
        self.assertIn("Query 2\ndefinition checkout.py", text)
        self.assertIn("Query 3\nno_match", text)
        data = json.loads(self.tools.cli(root, request, as_json=True).stdout)
        self.assertEqual(data["budget_each"], 384)
        self.assertEqual(len(data["results"]), 3)
        self.assertLessEqual(data["estimated_tokens"], request["budget"])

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


class ReceiptProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.base = Path(temp.name).resolve()
        cls.protocols = Protocols(cls.base, reuse=True)
        cls.addClassCleanup(cls.protocols.close)

    def response(self, channel, root, args):
        if channel == "mcp":
            response = self.protocols.mcp(root, args)
            self.assertFalse(response["isError"], response)
            self.assertNotIn("structuredContent", response)
            (part,) = response["content"]
            text = part["text"]
        else:
            response = self.protocols.cli(root, args)
            self.assertEqual(response.returncode, 0, response.stderr)
            text = response.stdout.removesuffix("\n")
        self.assertLessEqual(estimate(text + "\n"), args.get("budget", 1600))
        body, marker, receipt = text.rpartition("\nreceipt ")
        self.assertTrue(marker, text)
        self.assertRegex(receipt, "^r[A-Za-z0-9_-]{23}$")
        reference = body.split("]", 1)[0].split()[-1]
        return body, receipt, reference

    def test_receipt_scenarios_across_both_transports(self):
        for name in ("delta", "detail-upgrade", "compaction", "new-edge", "isolation"):
            case = SCENARIOS[name]
            root = create(self.base / name, case["fixture"])
            state = {"cli": {}, "mcp": {}}
            sequence = 0
            for step in case["steps"]:
                if "request" not in step:
                    if name == "isolation":
                        root = create(self.base / "second", case["fixture"])
                    else:
                        mutate(root, step)
                    continue
                with self.subTest(name=name, step=sequence):
                    rendered = {}
                    for channel in state:
                        args = step["request"].copy()
                        if args.get("delta_from"):
                            args["delta_from"] = state[channel][
                                args["delta_from"].split(".")[1]
                            ][0]
                        if args.get("ref"):
                            args["ref"] = state[channel][args["ref"].split(".")[1]][1]
                        body, receipt, ref = self.response(channel, root, args)
                        if step.get("save"):
                            state[channel][step["save"]] = (receipt, ref)
                        rendered[channel] = body
                    self.assertEqual(rendered["cli"], rendered["mcp"])
                    text = rendered["cli"]
                    if name == "delta" and sequence == 1:
                        self.assertIn("unchanged", text)
                        self.assertNotIn("return total", text)
                    elif name == "delta" and sequence == 3:
                        self.assertIn("return total - 4", text)
                        self.assertNotIn("return total - 5", text)
                    elif name == "detail-upgrade" and sequence == 0:
                        self.assertNotIn("return total", text)
                    elif name == "new-edge":
                        if sequence:
                            self.assertIn("cart.py:4", text)
                    else:
                        self.assertIn("return total - 5", text)
                    sequence += 1

    def test_cli_and_mcp_recipients_are_separate_and_clear_is_immediate(self):
        root = create(self.base / "clear", "python")
        args = {"symbol": "pricing.discount", "detail": "implementation"}
        _, receipt, _ = self.response("cli", root, args)
        request = dict(args, delta_from=receipt)
        self.assertIn("return total - 5", self.response("mcp", root, request)[0])
        self.assertIn("unchanged", self.response("cli", root, request)[0])
        command = [sys.executable, "-m", "app.interfaces.cli", "clear-receipts"]
        subprocess.run(
            command, env=self.protocols.env, capture_output=True, check=True, timeout=20
        )
        self.assertIn("return total - 5", self.response("cli", root, request)[0])

    def test_cli_overrides_and_json_receipts(self):
        root = create(self.base / "overrides", "python")
        req = {"symbol": "pricing.discount", "detail": "implementation", "budget": 128}
        first = self.protocols.cli(root, dict(req, reuse=True), as_json=True)
        data = json.loads(first.stdout)
        self.assertTrue(data["receipt"])
        self.assertEqual(estimate(first.stdout), data["estimated_tokens"])
        self.assertLessEqual(data["estimated_tokens"], 128)
        disabled = self.protocols.cli(
            root, {**req, "delta_from": data["receipt"], "no-reuse": True}, as_json=True
        )
        self.assertNotIn("receipt", json.loads(disabled.stdout))
        self.assertIn("total - 5", disabled.stdout)
