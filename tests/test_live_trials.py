"""Exercise planning and accounting locally without making provider calls."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmarks.trials import synthetic, visible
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
    def test_extension_usage_and_failed_calls_stay_separate(self):
        call = dict(
            type="tool_execution_end",
            toolName="mcp__firelens__firelens_context",
            isError=True,
        )
        message = dict(
            role="assistant",
            usage={"totalTokens": 25},
            content=[{"text": "Done"}],
            stopReason="stop",
        )
        events = [(1, call), (2, dict(type="message_end", message=message))]
        counts, answer = synthetic.summarize("pi", events)
        self.assertEqual((counts["mcp_calls"], counts["mcp_successes"]), (1, 0))
        self.assertEqual((counts["total"], answer), (25, "Done"))
        call = {
            "type": "tool_use",
            "part": {
                "tool": "firelens_firelens_context",
                "state": {"status": "completed"},
            },
        }
        counts, answer = synthetic.summarize("opencode", [(1, call)])
        self.assertFalse(answer)
        self.assertEqual(counts["mcp_successes"], 1)
        self.assertIsNone(counts["total"])
        turns = [
            {"info": {"role": "assistant", "tokens": {"total": value}}}
            for value in (12, 20)
        ]
        self.assertEqual(synthetic.export_total({"messages": turns}), 32)
        turns[-1]["info"]["tokens"] = {}
        self.assertIsNone(synthetic.export_total({"messages": turns}))

    def test_only_unique_source_lines_repeated_across_results_count(self):
        text = "def read_customer_record():"
        duplicate = "    return duplicate_value"
        sources = {"store.py": f"{text}\n{duplicate}\n{duplicate}\nshort".encode()}
        unique = visible.unique_lines(sources)
        self.assertEqual(unique, {text})
        markers = visible.markers(sources, {"store.py": [1, 2]})
        with self.assertRaises(ValueError):
            visible.markers(sources, {"store.py": [0]})

        def completed(kind, **values):
            item = dict(status="completed", type=kind, **values)
            return {"type": "item.completed", "item": item}

        mcp = completed(
            "mcp_tool_call",
            server="firelens",
            result={"content": [{"text": f"1 {text}\n1 {text}"}]},
        )
        native = completed(
            "command_execution",
            aggregated_output=f"store.py:1: {text}\n2-{duplicate}",
        )
        first = visible.measure("codex", [(1, mcp)], unique, markers)
        self.assertEqual(first["repeated_lines"], 0)
        result = visible.measure("codex", [(1, mcp), (4, native)], unique, markers)
        for key in (
            "visible_lines",
            "repeated_lines",
            "shared_lines",
            "reread_lines",
            "native_with_overlap",
            "native_only_previous_mcp_lines",
            "eligible_markers",
            "visible_markers",
            "first_marker_seconds",
        ):
            self.assertEqual(result[key], 1)
        self.assertEqual(result["first_marker_source"], "firelens")

    def test_claude_ignores_tool_discovery_and_errors_when_matching_lines(self):
        line = "    return original_sources"
        events = []
        for n, name in enumerate(["ToolSearch", "Read", "Grep", MCP_TOOL]):
            request = {"type": "tool_use", "name": name, "id": str(n)}
            response = {
                "type": "tool_result",
                "tool_use_id": str(n),
                "content": [{"text": f"9\t{line}"}],
                "is_error": n == 1,
            }
            events.append((n, {"type": "assistant", "message": {"content": [request]}}))
            events.append((n, {"type": "user", "message": {"content": [response]}}))
        known = {line.strip()}
        result = visible.measure("claude", events, known, known)
        self.assertEqual(result["first_marker_seconds"], 2)
        self.assertEqual(result["first_marker_source"], "native")
        self.assertEqual(result["shared_lines"], 1)
        self.assertEqual(result["reread_lines"], 0)

    @patch.object(Path, "exists", return_value=False)
    @patch.object(Path, "is_symlink", return_value=False)
    def test_auto_trials_leave_question_unchanged_and_run_the_handler(self, *_):
        args = [Path("/source"), Path("/index")]
        plan = schedule([{"id": "probe"}], 1, 123, first=True, auto=True)
        self.assertCountEqual([r["arm"] for r in plan], ["native", "auto", "first"])
        for client in ("claude", "codex"):
            native = command(client, "model", "native", "question", *args)
            auto = command(
                client, "model", "auto", "question", *args, Path("/out/hook")
            )
            self.assertEqual(native[-1], auto[-1])
            self.assertNotIn("firelens_context", auto[-1])
            self.assertIn("route --client " + client, " ".join(auto))
            self.assertIn("UserPromptSubmit", " ".join(auto))
            self.assertNotIn("UserPromptSubmit", " ".join(native))

    @patch.object(Path, "exists", return_value=True)
    def test_auto_trials_refuse_other_codex_hooks(self, _):
        with self.assertRaisesRegex(ValueError, "without other Codex hooks"):
            command(
                "codex",
                "model",
                "auto",
                "question",
                Path("/source"),
                Path("/index"),
                Path("/out/hook"),
            )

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
