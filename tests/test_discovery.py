import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core.config import Settings
from app.core.context import ContextRequest
from app.core.runtime import build_runtime
from app.storage.database import IndexReader
from benchmarks.fixtures.discovery import create


class DiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        cls.root = create(base / "repo")
        (cls.root / "more.py").write_text(
            "theLabel = 'étiquette'\n"
            "other = 'étiquetteB'\n"
            "def run(): pass\n"
            "run()\n"
            "run()\n"
            "debug = 'a.b?\\t'\n" + "token = 'repeat'\n" * 201
        )
        cls.runtime = build_runtime(
            Settings(allowed_roots=[cls.root], data_dir=base / "indexes")
        )
        cls.runtime.index_repository(cls.root)

    def ask(self, as_json=False, **kwargs):
        request = ContextRequest(**kwargs)
        result = self.runtime.context(request, as_json=as_json)
        self.assertTrue(result.fits(request.budget, as_json))
        return result

    def test_literal_keeps_sites_and_ignores_word_fragments(self):
        result = self.ask(literal="trace_label")
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.items[0]["lines"], [2, 4])
        self.assertIn("billing/ingest.py:2,4", result.render())
        self.assertNotIn("_backup", result.render())
        self.assertNotIn(
            "source", self.ask(literal="trace_label", detail="location").items[0]
        )
        self.assertEqual(
            self.ask(literal="trace_label", path="tests").status, "no_match"
        )
        self.assertEqual(self.ask(literal="Trace_Label").status, "no_match")

    def test_literal_finds_all_lines_even_for_exact_symbols_without_fts(self):
        with patch.object(IndexReader, "_can_read_fts", return_value=False):
            self.assertEqual(
                self.ask(literal="run", path="more.py").items[0]["lines"], [3, 4, 5]
            )
            self.assertEqual(self.ask(literal="étiquette").items[0]["lines"], [1])
            self.assertEqual(self.ask(literal="a.b?").items[0]["lines"], [6])
            self.assertEqual(self.ask(literal="run() ").status, "no_match")
            self.assertEqual(self.ask(literal="missing' OR 1").status, "no_match")

    def test_implicit_identifiers_do_not_expand_to_loose_or_fuzzy_matches(self):
        for query in ("theLabel", "trace_label"):
            result = self.ask(query=query, include=["references"])
            self.assertEqual(result.status, "partial")
            self.assertEqual([x["group"] for x in result.items], ["literal"])
            self.assertIn("Text only", result.render())
        for query in ("missing_trace_label", "theOtherLabel"):
            self.assertEqual(self.ask(query=query).status, "no_match")

    def test_literal_limits_and_page_boundaries_are_explicit(self):
        for as_json in (False, True):
            cursor = None
            lines = []
            while True:
                result = self.ask(as_json, literal="repeat", budget=300, cursor=cursor)
                self.assertTrue(result.truncated)
                self.assertEqual(result.status, "partial")
                lines.extend(n for item in result.items for n in item["lines"])
                cursor = result.cursor
                if not cursor:
                    break
            self.assertEqual(lines, list(range(7, 207)))

    def test_literal_validates_before_lookup(self):
        for args in (
            {"literal": "value", "symbol": "value"},
            {"literal": "a\nb"},
            {"literal": " "},
        ):
            with self.assertRaises(ValueError):
                ContextRequest(**args)
