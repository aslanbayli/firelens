import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmarks.trials.accounting import (
    CLIENTS,
    ESTIMATE,
    INPUT,
    OUTPUT,
    READ,
    REASONING,
    TOTAL,
    WRITE,
    normalize,
    prepare,
    usage,
)
from benchmarks.trials.paired import evaluate
from benchmarks.trials.pilot import TASKS, manifest
from benchmarks.trials.pilot import prepare as prepare_project
from benchmarks.trials.plan import schedule, verify_plan
from benchmarks.trials.report import render


def spec():
    return dict(
        harness="codex",
        harness_version="test-build",
        model_revision="frozen-test",
        reasoning_effort="test",
        settings_digest="settings",
        cache_state="cold",
        platform="test-os",
        timeout_seconds=60,
        token_ceiling=5000,
        context_limit=10000,
        firelens_revision="sha",
        graphify_version="0.9.130",
        holdout_repositories=["reserved"],
        tasks=[
            dict(
                task_id=f"task-{n}",
                task_family="one-file" if n == 0 else "edit",
                repository="private/project",
                commit="pinned",
                language="python",
                oracle=f"private-oracle-{n}",
            )
            for n in range(12)
        ],
    )


def attempt(arm, total, task=0, success=True, **options):
    settings = spec()
    tasks = settings.pop("tasks")
    row = dict(
        settings,
        **tasks[task],
        arm=arm,
        repeat=0,
        schema_version=1,
        status="completed",
        success=success,
        tokens={TOTAL: total},
        usage_source="provider",
        unique_model_calls=1,
    )
    return {**row, **options}


def call(name, **values):
    row = dict(
        call_id=name,
        input=100,
        cached_read=20,
        cache_write=10,
        output=40,
        reasoning=15,
        input_includes_read=True,
        input_includes_write=False,
        output_includes_reasoning=True,
    )
    return {**row, **values}


class AccountingTests(unittest.TestCase):
    def test_normalize_disjoint_counters_without_duplicate_cache_or_reasoning(self):
        first = normalize(call("a"))
        self.assertEqual(
            first,
            {INPUT: 110, READ: 20, WRITE: 10, OUTPUT: 40, REASONING: 15, TOTAL: 150},
        )
        second = normalize(
            call(
                "b",
                input_includes_read=False,
                input_includes_write=True,
                output_includes_reasoning=False,
            )
        )
        self.assertEqual(second[INPUT], 120)
        self.assertEqual(second[OUTPUT], 55)
        self.assertEqual(second[TOTAL], 175)
        row, _ = prepare(attempt("A", 150, model_calls=[call("a")]))
        self.assertEqual(row["fresh_input"], 80)

    def test_partial_metrics_are_missing_without_zero_imputation(self):
        self.assertIsNone(normalize(call("a", cache_write=None))[INPUT])
        self.assertEqual(normalize(call("a", reasoning=None))[TOTAL], 150)
        self.assertIsNone(
            normalize(call("a", output_includes_reasoning=False, reasoning=None))[TOTAL]
        )
        row, _ = prepare(
            attempt(
                "A", None, usage_source="estimate", tokens={TOTAL: 120, ESTIMATE: 30}
            )
        )
        self.assertIsNone(row[TOTAL])
        self.assertEqual(row[ESTIMATE], 30)
        with self.assertRaises(ValueError):
            normalize(call("a", input_includes_read=None))

    def test_unique_parent_and_child_invocations_are_counted_once(self):
        parent, child = call("parent"), call("child")
        tokens, ids = usage([parent, child, child])
        self.assertEqual(ids, {"parent", "child"})
        self.assertEqual(tokens[TOTAL], 300)
        with self.assertRaises(ValueError):
            usage([parent, call("parent", output=100)])
        with self.assertRaises(ValueError):
            usage([call("parent", aggregate=True)])
        with self.assertRaises(ValueError):
            prepare(attempt("A", 300, model_calls=[parent]))
        with self.assertRaises(ValueError):
            evaluate([attempt(arm, 150, model_calls=[child]) for arm in "AC"])

    def test_invalid_counters_fail_closed(self):
        for field, value in (
            ("input", -1),
            ("output", False),
            ("reasoning", 41),
            ("cached_read", 110),
            ("cache_write", float("nan")),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                normalize(call("test", **{field: value}))
        with self.assertRaises(ValueError):
            prepare(attempt("A", None, tokens={INPUT: 100, OUTPUT: 40, TOTAL: 130}))
        with self.assertRaises(ValueError):
            prepare(attempt("A", 100, unique_model_calls=0))


class PairedTests(unittest.TestCase):
    def test_pilot_pins_sources_and_keeps_oracles_out_of_worktrees_and_records(self):
        tasks = manifest()
        self.assertEqual(len(tasks), 12)
        self.assertEqual(len({r["repository"] for r in tasks}), 6)
        self.assertTrue(all(len(t["commit"]) == 40 for t in tasks))
        self.assertEqual(len({t["oracle"] for t in tasks}), 12)
        scheduled = schedule(dict(spec(), tasks=tasks))
        self.assertEqual(len(scheduled), 180)
        self.assertNotIn("turns", json.dumps(scheduled))
        for row in json.loads(TASKS.read_text()):
            self.assertTrue(row["turns"] and row["pass"])
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            directory = base / "project"
            with self.assertRaises(ValueError):
                prepare_project("share-contract", base, base)
            files = {"task.go": b"package demo\n", ".meta/solution.go": b"private"}
            with patch(
                "benchmarks.trials.pilot.examples", return_value=[("go", files)]
            ):
                root = prepare_project("share-contract", directory, base)
            self.assertEqual({p.name for p in root.iterdir()}, {".git", "task.go"})
            self.assertEqual((root / "task.go").read_bytes(), files["task.go"])

    def test_failures_contribute_usage_and_correctness_and_joint_deltas_are_separate(
        self,
    ):
        rows = [
            attempt("A", 100),
            attempt("A", 100, 1),
            attempt("C", 70),
            attempt("C", 200, 1, None, status="timeout"),
        ]
        report = evaluate(rows, draws=60)
        self.assertEqual(report["arms"]["C"]["tokens_per_success"], 270)
        pair = report["comparisons"]["C vs A"]
        self.assertAlmostEqual(pair["relative_saving"], -1.7)
        self.assertEqual(pair["pass_rate_difference"], -0.5)
        self.assertEqual(pair["joint_success_mean_token_difference"], -30)
        self.assertEqual(pair["joint_successes"], 1)
        self.assertEqual(len(pair["new_failures"]), 1)
        self.assertIsNone(pair["ci95"]["relative_saving"])
        self.assertEqual(report["arms"]["C"]["outcomes"]["timeout"], 1)

    def test_preset_comparison_and_standalone_graphify_adoption(self):
        observations = [
            attempt("B", 100, tool_calls=3, firelens_calls=1),
            attempt("C", 90, tool_calls=4, firelens_calls=2),
            attempt("G", 120, tool_calls=3, graphify_calls=2),
            attempt("B", 120, 1, tool_calls=1, firelens_calls=0),
            attempt("C", 110, 1, tool_calls=1, firelens_calls=1),
            attempt("G", 110, 1, tool_calls=1, graphify_calls=0),
        ]
        report = evaluate(observations, draws=20)
        comparison = report["comparisons"]["C vs B"]
        self.assertEqual(comparison["joint_success_mean_token_difference"], -10)
        self.assertAlmostEqual(comparison["one_file_median_overhead"], -0.1)
        self.assertEqual(report["arms"]["G"]["graphify_calls"], 2)
        self.assertEqual(report["arms"]["G"]["used_graphify"], 1)
        self.assertIsNone(report["arms"]["C"]["used_graphify"])
        self.assertEqual(report["arms"]["C"]["used_firelens"], 2)
        self.assertEqual(report["arms"]["B"]["used_firelens"], 1)
        html = render(report)
        self.assertIn("C vs B", html)
        self.assertIn("Graphify", html)
        self.assertIn("-10.0%", html)
        observations[2]["graphify_calls"] = None
        missing = evaluate(observations, draws=0)["arms"]["G"]
        self.assertIsNone(missing["used_graphify"])
        self.assertIsNone(missing["graphify_calls"])
        with self.assertRaisesRegex(ValueError, "exceed all tool calls"):
            prepare(attempt("G", 120, tool_calls=1, graphify_calls=2))

    def test_no_success_no_partner_and_missing_usage_do_not_generate_savings(self):
        for row in (
            attempt("C", 30, success=False),
            attempt("C", None),
            attempt("C", 30, usage_source="estimate"),
        ):
            report = evaluate([attempt("A", 100), row])
            self.assertIsNone(report["comparisons"]["C vs A"]["relative_saving"])
        report = evaluate([attempt("A", 100), attempt("C", 80, 1)])
        self.assertEqual(
            report["comparisons"]["C vs A"], {"paired": False, "unmatched": 2}
        )

    def test_resampling_keeps_each_task_and_its_repeats_together(self):
        rows = []
        for n in range(3):
            for repeat in (0, 1):
                rows.append(attempt("A", 100, n, repeat=repeat))
                rows.append(attempt("C", 50 if repeat else 100, n, repeat=repeat))
        report = evaluate(rows, draws=200)
        pair = report["comparisons"]["C vs A"]
        self.assertEqual(pair["ci95"]["relative_saving"], [0.25, 0.25])
        self.assertEqual(pair["pairs"], 6)
        self.assertEqual(pair["tasks"], 3)
        self.assertEqual(pair["one_file_median_overhead"], -0.25)
        self.assertEqual(evaluate(list(reversed(rows)), draws=200), report)

    def test_settings_and_run_identity_are_mandatory(self):
        for option in (
            dict(harness="pi"),
            dict(settings_digest="other"),
            dict(oracle="different"),
            dict(commit="moved"),
            dict(status="abandoned"),
            dict(model_revision="new"),
            dict(firelens_revision=None),
        ):
            with self.subTest(option=option), self.assertRaises(ValueError):
                evaluate([attempt("A", 50), attempt("C", 60, **option)])
        with self.assertRaises(ValueError):
            evaluate([attempt("A", 50), attempt("A", 50)])
        with self.assertRaises(ValueError):
            evaluate(schedule(spec()))

    def test_aggregate_reports_do_not_repeat_sensitive_fields(self):
        secret = "sample-private-value</script>"
        report = evaluate(
            [attempt("A", 100, repository=secret, notes=secret, model_revision=secret)]
        )
        for text in (render(report), json.dumps(report)):
            self.assertNotIn("sample-private-value", text)
            self.assertNotIn("private-oracle", text)
            self.assertNotIn("<script", text)
        self.assertIn("default-src 'none'", render(report))

    def test_schedule_is_balanced_reproducible_and_separates_holdouts(self):
        for client in CLIENTS:
            setup = {**spec(), "harness": client}
            rows = schedule(setup)
            self.assertEqual(rows, schedule(setup))
            self.assertNotEqual(rows, schedule(setup, seed=23))
            self.assertEqual(len(rows), 12 * 3 * 5)
            for k in range(0, len(rows), 5):
                block = rows[k : k + 5]
                self.assertEqual({r["arm"] for r in block}, set("ABCDG"))
                self.assertEqual(len({(r["task_id"], r["repeat"]) for r in block}), 1)
        with self.assertRaises(ValueError):
            schedule({**spec(), "holdout_repositories": ["private/project"]})

    def test_plan_detects_dropped_tasks_and_changes_even_when_arms_still_pair(self):
        settings = {**spec(), "arms": "AC", "tasks": spec()["tasks"][:2]}
        plan = schedule(settings, repeats=1)
        rows = [attempt(arm, 100, task=n) for n in range(2) for arm in "AC"]
        verify_plan(plan, list(reversed(rows)))
        with self.assertRaisesRegex(ValueError, "Missing 2"):
            verify_plan(plan, rows[:2])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            verify_plan(plan, rows + rows[:1])
        with self.assertRaisesRegex(ValueError, "oracle changed"):
            verify_plan(plan, [dict(row, oracle="different") for row in rows])
        with self.assertRaisesRegex(ValueError, "unscored"):
            verify_plan(rows, rows)

    def test_cli_generates_private_schedule_and_optional_self_contained_report(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            setup, plan, records, summary, html = (
                base / k for k in ("spec", "plan", "rows", "summary", "result.html")
            )
            setup.write_text(
                json.dumps({**spec(), "arms": "AC", "tasks": spec()["tasks"][:1]})
            )
            records.write_text(
                "".join(json.dumps(attempt(a, 100)) + "\n" for a in "AC")
            )
            for args in (
                ["plan", setup, "--repeats", "1", "--output", plan],
                [
                    "report",
                    records,
                    "--plan",
                    plan,
                    "--output",
                    summary,
                    "--html",
                    html,
                ],
            ):
                subprocess.run(
                    [sys.executable, "-m", "benchmarks.trials", *args], check=True
                )
            self.assertEqual(len(plan.read_text().splitlines()), 2)
            self.assertTrue(json.loads(summary.read_text())["plan_verified"])
            self.assertIn("Every planned attempt", html.read_text())
            self.assertEqual(json.loads(summary.read_text())["distinct_tasks"], 1)
            self.assertIn("Tokens per success", html.read_text())
