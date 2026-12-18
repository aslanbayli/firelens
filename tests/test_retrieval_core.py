import tempfile
import unittest
from pathlib import Path

from app.core.config import Settings
from app.core.runtime import build_runtime
from app.indexing.blocks import lexical_blocks, terms
from app.search.fuzzy import fuzzy_score, levenshtein_distance
from benchmarks.fixtures.repository import create


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root = create(base / "project", "python")
        self.runtime = build_runtime(
            Settings(
                data_dir=base / "data",
                allowed_roots=[self.root],
                graph_provider="python",
            )
        )
        (self.root / "notes.md").write_text(
            "# First\nNot applicable\n# Setting up\nPortable compatibility test\n"
        )
        (self.root / "guide.rst").write_text(
            "Python guide\n=============\nReusable settings\n"
        )
        self.runtime.index_repository(self.root)

    def test_lexical_terms_are_bounded_and_plain(self):
        self.assertEqual(
            terms('getHTTPStatus OR "name" *'),
            ("gethttpstatus", "get", "http", "status", "or", "name"),
        )
        self.assertEqual(len(terms(" ".join(map(str, range(150))))), 32)
        self.assertEqual(len(list(lexical_blocks(b"# Intro\nA\n# Section\nB\n"))), 2)

    def test_exact_lexical_and_fuzzy_fallback(self):
        for query, mode, file in [
            ("pricing.discount", "exact", "pricing.py"),
            ("discout", "fuzzy", "display.py"),
            ("portable compatibility", "lexical", "notes.md"),
            ("reusable settings", "lexical", "guide.rst"),
        ]:
            with self.subTest(query=query):
                result = self.runtime.search_code(self.root, query)
                self.assertEqual(result.mode, mode)
                self.assertEqual(result.ranked_results[0].file_path, file)

    def test_path_restricts_every_search_channel(self):
        for mode, query in [
            ("exact", "discount"),
            ("fuzzy", "discout"),
            ("lexical", "total"),
            ("graph", "discount"),
        ]:
            with self.subTest(mode=mode):
                hits = self.runtime.search_code(
                    self.root, query, mode, path="pricing.py"
                ).ranked_results
                self.assertEqual({hit.file_path for hit in hits}, {"pricing.py"})
                self.assertEqual(
                    self.runtime.search_code(
                        self.root, query, mode, path="pricing"
                    ).ranked_results,
                    [],
                )

    def test_explicit_lexical_search_includes_docs_even_when_a_symbol_matches(self):
        (self.root / "manual.md").write_text("# Guide\nApply the discount.\n")
        self.runtime.index_repository(self.root)
        result = self.runtime.search_code(
            self.root, "discount", mode="lexical", top_k=20
        )
        self.assertIn("manual.md", {hit.file_path for hit in result.ranked_results})
        self.assertTrue(all(hit.evidence == "lexical" for hit in result.ranked_results))

    def test_literal_fts_metacharacters_cannot_change_sql(self):
        for query in ("*?", '" OR 1=1 --', "discount NEAR(*", "🧩"):
            self.runtime.search_code(self.root, query, "lexical")
        self.assertEqual(
            len(
                self.runtime.search_code(self.root, "discount", "exact").ranked_results
            ),
            2,
        )

    def test_fuzzy_work_is_bounded(self):
        self.assertEqual(levenshtein_distance("kitten", "sitting"), 3)
        self.assertEqual(fuzzy_score("unknown", "c" * 600), 0.0)
        self.assertEqual(fuzzy_score("x" * 300, "unknown"), 0.0)

    def test_search_output_cap_always_preserves_exact_location(self):
        result = self.runtime.search_code(
            self.root, "pricing.discount", "exact", max_snippet_chars=1
        )
        (hit,) = result.ranked_results
        self.assertTrue(hit.snippet_truncated)
        self.assertEqual(
            (hit.file_path, hit.start_line, hit.end_line), ("pricing.py", 1, 2)
        )
        self.assertLessEqual(len(hit.snippet), 1)
