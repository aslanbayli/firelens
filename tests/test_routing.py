import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core.context import ContextRequest
from app.core.routing import decide
from app.interfaces.harnesses import HARNESSES
from app.interfaces.routing import MAX_INPUT, MAX_PROMPT, route
from app.storage.paths import default_database_path


class RoutingTests(unittest.TestCase):
    def test_choose_by_intent_before_location(self):
        cases = {
            "What calls send_email()?": ("firelens", "callers"),
            "Which tests exercise the caller of this function?": ("firelens", "tests"),
            "What does process_order call?": ("firelens", "callees"),
            "Trace a request through the handlers": ("hybrid", "flow"),
            "Identify the caller at app/src/lib.rs:46": ("hybrid", "trace"),
            "Review the staged changes": ("firelens", "changes"),
            "What would break if I change this interface?": ("hybrid", "impact"),
            "Explain the implementation and cite a test": ("firelens", "behavior"),
            "In lib.py what does line 39 return?": ("native", "local"),
            "Fix the typo in src/entry.ts": ("native", "local"),
            "Tell me a joke": ("defer", "unclear"),
            "Run the tests": ("defer", "unclear"),
        }
        for prompt, expected in cases.items():
            with self.subTest(prompt=prompt):
                choice = decide(prompt)
                self.assertEqual((choice.route, choice.intent), expected)
                if choice.task:
                    # The strategy can be used with a real anchor.
                    anchor = (
                        {"diff": "staged"}
                        if choice.task == "review"
                        else {"query": "sample"}
                    )
                    ContextRequest(**anchor, **choice.data()["strategy"])

    def test_simple_requests_and_explicit_preferences_are_silent(self):
        for prompt in (
            "Use only grep. Who calls subscribe?",
            "What calls subscribe? Don't use MCP.",
            "Trace the call chain without FireLens",
            "Find callers without using FireLens",
            "Use native search to trace a request.",
            "Add trace logging",
            "Find every occurrence of access_key",
            "Find the exact identifier user_role and downstream uses",
            "Read server.go:91",
            "Fix a typo.",
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNone(decide(prompt).task)
                self.assertEqual(route({"prompt": prompt}, "codex", False), {})
                self.assertEqual(route({"prompt": prompt}, "pi", False), "")

    def test_cold_index_does_not_trigger_a_scan(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            repo = root / "project"
            repo.mkdir()
            data = root / "data"
            payload = {"prompt": "How does the cache work?", "cwd": str(repo)}
            with patch.dict(os.environ, FIRELENS_DATA_DIR=str(data)):
                self.assertEqual(route(payload, None, True)["intent"], "cold_index")
                self.assertFalse(data.exists())
                self.assertEqual(list(repo.iterdir()), [])
                db = default_database_path(repo, data)
                db.parent.mkdir(parents=True)
                db.write_bytes(b"presence only")
                self.assertEqual(route(payload, None, True)["route"], "firelens")
                self.assertEqual(db.read_bytes(), b"presence only")
                payload["index_available"] = False
                self.assertEqual(route(payload, None, True)["route"], "defer")

    def test_injection_uses_only_fixed_text(self):
        marker = "never-send-this-phrase"
        payload = {"prompt": f"Which tests cover this? $(echo {marker})"}
        for client, spec in HARNESSES.items():
            with self.subTest(client=client):
                response = route(payload, client, False)
                self.assertNotIn(marker, str(response))
                if spec.event:
                    body = response["hookSpecificOutput"]
                    self.assertEqual(body["hookEventName"], spec.event)
                    self.assertIn("firelens_context", body["additionalContext"])
                elif spec.routing == "extension":
                    self.assertIn("firelens_context", response)
                else:
                    self.assertIsNone(response)
        self.assertIn("firelens context CLI", route(payload, "pi", False))
        for client, spec in HARNESSES.items():
            if spec.routing != "rule":
                response = str(route(payload, client, False))
                self.assertIn(spec.tool_name, response)
                self.assertEqual("ToolSearch" in response, client == "claude")

    def test_portable_decision_and_capabilities(self):
        payload = {"prompt": "Who calls parse_audit()?", "capabilities": {"mcp": False}}
        self.assertEqual(route(payload, None, True)["route"], "native")
        payload["capabilities"]["cli"] = True
        response = route(payload, None, True)
        self.assertEqual(response["strategy"]["include"], ["definition", "callers"])
        cli = route(payload, "pi", False)
        self.assertNotIn("firelens_context", cli)
        self.assertIn("--task locate --include definition,callers", cli)
        payload["capabilities"]["mcp"] = True
        self.assertIn(
            json.dumps(response["strategy"], separators=(",", ":")),
            route(payload, "pi", False),
        )
        payload["capabilities"]["context_injection"] = False
        self.assertFalse(route(payload, "claude", False))

    def invoke(self, raw, *args):
        return subprocess.run(
            [sys.executable, "-m", "app.interfaces.cli", "route", *args],
            input=raw,
            capture_output=True,
            timeout=5,
        )

    def test_hook_input_failures_are_nonblocking_and_private(self):
        for raw in (
            b"private malformed JSON",
            b'{"prompt":"private","hook_event_name":"PostToolUse"}',
            b'{"prompt":"private","capabilities":[]}',
            b"[" * 2000,
            json.dumps({"prompt": "private" * MAX_PROMPT}).encode(),
            b"x" * (MAX_INPUT + 1),
        ):
            result = self.invoke(raw, "--client", "claude")
            self.assertEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout), {})
            self.assertFalse(result.stderr)
        self.assertFalse(self.invoke(b"invalid", "--client", "opencode").stdout)
        result = self.invoke(b"private", "--json")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(b"private", result.stderr)

    def test_command_receives_stdin_and_emits_only_the_decision(self):
        raw = b'{"prompt":"Who calls redacted()?"}'
        result = self.invoke(raw, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(b"redacted", result.stdout)
        self.assertEqual(json.loads(result.stdout)["route"], "firelens")
        result = self.invoke(raw, "--client", "gemini")
        self.assertEqual(
            json.loads(result.stdout)["hookSpecificOutput"]["hookEventName"],
            "BeforeAgent",
        )
