"""Exercise planning and accounting locally without making provider calls."""

import json
import tempfile
import unittest
from pathlib import Path

from benchmarks.trials.live import (
    MCP_TOOL,
    cases,
    command,
    prepare_source,
    schedule,
    summarize,
)
from benchmarks.trials.live_report import scored, summary


class LiveTrialTests(unittest.TestCase):
    def test_guidance_applies_only_to_the_isolated_mcp_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            source = base / "source"
            source.mkdir()
            (source / "example.py").write_text("def method(): pass\n")
            (source / "AGENTS.md").write_text("original instructions")
            root, _, info = prepare_source("snapshot", source, base, "codex")
            self.assertEqual(
                (source / "AGENTS.md").read_text(), "original instructions"
            )
            self.assertNotIn("original instructions", (root / "AGENTS.md").read_text())
            self.assertIn("firelens_context", (root / "AGENTS.md").read_text())
            self.assertFalse((base / "snapshot/AGENTS.md").exists())
            self.assertNotEqual(info["digest"], info["native_digest"])
            arms = schedule([{"id": "q"}], 1, 0, first=False, guidance=True)
            self.assertCountEqual([r["arm"] for r in arms], ["native", "guided"])

    def test_scored_pairs_preserve_failures_and_alternative_solutions(self):
        plan = schedule([{"id": "probe"}], 1, 7, True)
        records = []
        grades = []
        for i, row in enumerate(plan):
            failed = row["arm"] == "first"
            records.append(
                {
                    **row,
                    "trial": i,
                    "status": "timeout" if failed else "completed",
                    "seconds": 1,
                    "tool_turns": 1,
                    "mcp_calls": int(failed),
                    "mcp_successes": 0,
                    "native_calls": 1,
                    "input": 8,
                    "output": 2,
                    "total": 10,
                }
            )
            grades.append(
                {"first": "fail", "native": "pass", "optional": "alternative"}[
                    row["arm"]
                ]
            )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "plan.json").write_text(
                json.dumps({"plan": plan, "client": "codex"})
            )
            (root / "attempts.jsonl").write_text("\n".join(map(json.dumps, records)))
            with self.assertRaises(ValueError):
                scored(root, grades[:-1])
            with self.assertRaises(ValueError):
                scored(root, ["pass"] * len(grades))
            rows = scored(root, grades)
        self.assertEqual(summary(rows)["arms"]["optional"]["passed"], 1)
        self.assertEqual(summary(rows, strict=True)["arms"]["optional"]["passed"], 0)
        self.assertIsNone(summary(rows)["arms"]["first"]["tokens_per_pass"])
        self.assertEqual(
            summary(rows)["vs_native"]["first"]["pass_rate_difference"], -1
        )
        with self.assertRaises(ValueError):
            summary(rows + [{**rows[0], "client": "claude"}])

    def test_balanced_schedule_shared_prompt_and_isolated_server(self):
        tasks = cases(None)
        plan = schedule(tasks, 2, 17, True)
        self.assertEqual(plan, schedule(tasks, 2, 17, True))
        self.assertEqual(len(plan), 6 * len(tasks))
        for row in tasks:
            for repeat in (0, 1):
                self.assertCountEqual(
                    [
                        p["arm"]
                        for p in plan
                        if p["repeat"] == repeat and p["id"] == row["id"]
                    ],
                    ["native", "optional", "first"],
                )
        for client in ("claude", "codex"):
            native, optional, first = [
                command(
                    client,
                    "model",
                    arm,
                    tasks[0]["question"],
                    Path("/source"),
                    Path("/private-index"),
                )
                for arm in ("native", "optional", "first")
            ]
            self.assertEqual(native[-1], optional[-1])
            self.assertNotIn("FireLens", native[-1])
            self.assertNotIn(tasks[0]["oracle"], first[-1])
            self.assertIn("FireLens", first[-1])
            self.assertNotIn("surface.py", " ".join(native))
            self.assertIn("surface.py", " ".join(optional))
            self.assertIn("/private-index", " ".join(first))

    def test_codex_count_wrappers_and_actual_mcp_calls_separately(self):
        def item(**values):
            return {"type": "item.completed", "item": values}

        events = [
            (
                1,
                item(
                    id="m",
                    type="mcp_tool_call",
                    tool="firelens_context",
                    server="firelens",
                    status="completed",
                    result={"isError": False},
                ),
            ),
            (2, item(id="c", type="tool_call", tool="exec")),
            (3, item(type="agent_message", text="done", phase="final_answer")),
            (
                4,
                {
                    "type": "turn.completed",
                    "usage": {
                        "input_tokens": 500,
                        "cached_input_tokens": 350,
                        "output_tokens": 50,
                        "reasoning_output_tokens": 10,
                    },
                },
            ),
        ]
        result, answer = summarize("codex", events)
        self.assertEqual(answer, "done")
        self.assertEqual(result["total"], 550)
        self.assertEqual(result["tool_turns"], 1)
        self.assertEqual(result["mcp_successes"], 1)
        self.assertEqual(result["native_calls"], 0)
        self.assertEqual(result["first_lookup_seconds"], 1)

    def test_claude_adds_auxiliary_usage_once_and_excludes_failed_tool_results(self):
        model = {
            "inputTokens": 3,
            "cacheCreationInputTokens": 5,
            "cacheReadInputTokens": 7,
            "outputTokens": 11,
        }
        events = [
            (
                1,
                {
                    "type": "assistant",
                    "message": {
                        "content": [{"type": "tool_use", "id": "t", "name": MCP_TOOL}]
                    },
                },
            ),
            (
                2,
                {
                    "type": "user",
                    "message": {
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": "t",
                                "is_error": True,
                            }
                        ]
                    },
                },
            ),
            (
                3,
                {
                    "type": "result",
                    "modelUsage": {"main": model, "helper": model},
                    "usage": {
                        "input_tokens": 3,
                        "cache_creation_input_tokens": 5,
                        "cache_read_input_tokens": 7,
                        "output_tokens": 11,
                    },
                    "is_error": False,
                    "result": "answer",
                },
            ),
        ]
        result, answer = summarize("claude", events)
        self.assertEqual(answer, "answer")
        self.assertEqual(result["total"], 52)
        self.assertEqual(result["main_total"], 26)
        self.assertEqual(result["mcp_calls"], 1)
        self.assertEqual(result["mcp_successes"], 0)
        self.assertIsNone(result["first_lookup_seconds"])
        self.assertFalse(summarize("codex", [])[0]["answered"])
