import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path

from compression import zstd

from app.indexing.snapshot import Snapshot
from benchmarks.arb.abstention import support
from benchmarks.arb.adapters import Answer, answer, project
from benchmarks.arb.corpus import (
    CHECKSUMS,
    DATA_REVISION,
    inventory,
    prior_repositories,
    sources,
    stage,
    verify,
)
from benchmarks.arb.metrics import score, summary, targets


class CharacterMeter:
    def pack(self, text, budget):
        return text[:budget], min(len(text), budget)


class CorpusTests(unittest.TestCase):
    def test_disjoint_selection_excludes_new_commits_of_old_projects(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            manifest = base / "prior.json"
            prior = {
                "protocol": {"data": DATA_REVISION},
                "archives": CHECKSUMS,
                "snapshots": [{"repository": "used", "commit": "old"}],
            }
            manifest.write_text(json.dumps(prior))
            excluded = prior_repositories(manifest)
            self.assertEqual(excluded, ["used"])
            prior["protocol"]["data"] = "unexpected"
            manifest.write_text(json.dumps(prior))
            with self.assertRaises(ValueError):
                prior_repositories(manifest)
            path = base / "input.tar.zst"
            rows = [
                {
                    "id": repo,
                    "repo": repo,
                    "base_commit": "new",
                    "task_type": "code2test",
                    "query": {},
                    "gold": {},
                    "file_count": size,
                }
                for repo, size in (("used", 2000), ("fresh", 3000), ("large", 3001))
            ]
            payload = b"".join(json.dumps(row).encode() + b"\n" for row in rows)
            with (
                zstd.open(path, "wb") as output,
                tarfile.open(fileobj=output, mode="w|") as tar,
            ):
                for name in (
                    "benchmark/v2_code2test/samples.jsonl",
                    "corpus/v2_code2test/corpus_manifest.jsonl",
                ):
                    entry = tarfile.TarInfo(name)
                    entry.size = len(payload)
                    tar.addfile(entry, io.BytesIO(payload))
            selected = inventory(path, "code2test", 3000, exclude=excluded)
            self.assertEqual(list(selected), [("fresh", "new")])

    def row(self, name, kind="file", text="print(1)\n", commit="base"):
        return json.dumps(
            dict(
                repo="example",
                base_commit=commit,
                path=name,
                kind=kind,
                text=text,
                start_line=1,
            )
        )

    def test_only_selected_files_from_the_same_base_enter_the_corpus(self):
        rows = [
            self.row("../outside.py"),
            self.row("README.md"),
            self.row("example.py", "symbol"),
            self.row("out/.git/example.py"),
            self.row("lib.py", text="print(1)\n...[truncated]"),
            self.row("other.py"),
            self.row("lib.ts"),
            self.row("bad.py", text="none\0"),
        ]
        language, snapshot, prefixes = sources(rows, ("example", "base"))
        self.assertEqual(language, "python")
        self.assertEqual(
            snapshot.sources, {"lib.py": b"print(1)", "other.py": b"print(1)\n"}
        )
        self.assertEqual(prefixes, 1)
        with self.assertRaises(ValueError):
            sources([self.row("future.py", commit="later")], ("example", "base"))
        with self.assertRaises(ValueError):
            sources([self.row("dup.py")] * 2, ("example", "base"))

    def test_corruption_and_path_escape_stop_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            archive = base / "example"
            archive.write_text("unverified")
            with self.assertRaises(ValueError):
                verify(archive, "code2test")
            with self.assertRaises(ValueError):
                stage(Snapshot.from_sources({"../bogus.py": b""}), base / "corpus")
            self.assertFalse((base / "bogus.py").exists())

    def test_only_supplied_query_fields_drive_adapters(self):
        files = {"lib/source.py": b"def checkout(total):\n    return total\n"}
        review = project(
            "edit2ripple",
            {
                "anchor_file": "lib/source.py",
                "intent": "validate checkout",
                "anchor_diff": "@@ -2 +2 @@\n",
                "gold": "hiddenFix",
            },
            files,
        )
        self.assertEqual(review.at, "lib/source.py:2")
        self.assertNotIn("hiddenFix", review.terms)
        self.assertEqual(review.given, ("lib/source.py",))
        trace = project(
            "trace2code",
            {"failure_excerpt": 'File "/root/lib/source.py", line 2, in checkout'},
            files,
        )
        self.assertEqual(trace.at, "lib/source.py:2")
        self.assertEqual(trace.given, ())
        self.assertEqual(
            project(
                "code2test", {"implementation_files": ["lib/source.py"]}, files
            ).task,
            "test",
        )


class MetricTests(unittest.TestCase):
    def test_abstention_diagnostic_needs_whole_terms_in_the_same_block(self):
        files = {"src/tool.py": b"billing charge cart_total\n# tax\ncalculateRate()"}
        self.assertEqual(support("billing tax", files), "short_query")
        self.assertEqual(support("bill char calc", files), "no_whole_term")
        self.assertEqual(support("billing tax misc", files), "one_per_block")
        for query in (
            "billing charge misc",
            "cart_total abc xyz",
            "calculateRate abc xyz",
        ):
            with self.subTest(query=query):
                self.assertEqual(support(query, files), "identifier_or_pair")

    def test_targets_follow_published_file_labels(self):
        gold = {
            "related_tests": ["tests.py"],
            "root_cause_files": ["lib.py"],
            "must_context_files": [{"path": "util.py"}],
        }
        for family, path in (
            ("comment2context", "util.py"),
            ("trace2code", "lib.py"),
            ("code2test", "tests.py"),
        ):
            self.assertEqual(targets({"task_type": family, "gold": gold}), {path})
        self.assertEqual(
            targets({"task_type": "edit2ripple", "gold": {"files": ["affected.go"]}}),
            {"affected.go"},
        )
        self.assertEqual(
            targets({"task_type": "abstention", "gold": {"no_gold": True}}), set()
        )

    def test_only_complete_in_budget_citations_count(self):
        files = {"caller.py", "def.py", "test_it.py", "util.py"}
        row = {
            "task_type": "edit2ripple",
            "gold": {"files": ["test_it.py", "excluded.py"]},
        }
        text = "def.py:1 given\ncaller.py:2 caller\ncaller.py:4 repeated\n  test_it.py:2 injected\ntest_it.py:3 test\n"
        result = answer("v4_lexical", text, files)
        cut = score(
            row,
            ["def.py"],
            files,
            result,
            CharacterMeter(),
            text.index("test_it.py:3") + 4,
        )
        self.assertEqual(cut["files"], 1)
        self.assertEqual(cut["ranks"], [])
        full = score(row, ["def.py"], files, result, CharacterMeter(), 500)
        self.assertEqual(full["ranks"], [2])
        self.assertEqual(full["eligible_targets"], 1)
        report = summary([full])
        self.assertEqual(report["file_recall_at_5"], 0.5)
        self.assertEqual(report["reciprocal_rank"], 0.5)
        self.assertEqual(report["hit_at_3"], 1)
        self.assertIsNone(report["abstention_accuracy"])
        self.assertIsNone(report["wrong_confident_edges"])

    def test_source_less_graph_nodes_and_failure_are_not_valid_abstentions(self):
        graph = answer(
            "graphify",
            "NODE demo [src=test.py loc=1 community=]\nNODE ext [src=missing loc=2]",
            {"test.py"},
        )
        self.assertEqual(len(graph.citations), 1)
        row = {"task_type": "abstention", "gold": {"no_gold": True}}
        responses = [
            Answer("unavailable", [], False, "unavailable"),
            answer("graphify", "No matching nodes found.", {}),
        ]
        report = summary(
            [score(row, [], {}, r, CharacterMeter(), 100) for r in responses]
        )
        self.assertEqual(report["abstention_accuracy"], 0.5)
        self.assertEqual(report["failures"], 1)
        self.assertIsNone(report["hit_at_3"])

    def test_explicit_retry_charges_the_first_response_and_keeps_citations_in_order(
        self,
    ):
        from unittest.mock import patch

        from benchmarks.arb.adapters import Question, recovery

        frame = Answer("line reference", [(4, "known.py")], False)
        text = Answer("query reference", [(7, "found.py")], False)
        question = Question("change price", ("known.py",), "known.py:4", "refactor")
        with patch(
            "benchmarks.arb.adapters.context", side_effect=[frame, text]
        ) as invoke:
            result = recovery(None, question, 1000)
        self.assertEqual([c.args[2] for c in invoke.call_args_list], [250, 750])
        self.assertEqual(
            result.citations, [(4, "known.py"), (len(frame.text) + 8, "found.py")]
        )
        self.assertEqual(result.text, frame.text + "\n" + text.text)
        with patch("benchmarks.arb.adapters.context", return_value=text) as invoke:
            self.assertEqual(recovery(None, question, 1000), text)
        invoke.assert_called_once()
