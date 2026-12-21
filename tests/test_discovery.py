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
        mixed = cls.root / "formats"
        mixed.mkdir()
        (mixed / "formats.py").write_text(
            "def writeEnvelope(value): return value\n"
            "def openEnvelope(value): return value\n"
            "def send(): return writeEnvelope(1)\n"
        )
        (mixed / "test_write_envelope.py").write_text(
            "# The test body is unavailable.\n"
        )
        (mixed / "client.py").write_text(
            "def dispatch(payload): return writeEnvelope(payload)\n"
        )
        (mixed / "notes.md").write_text(
            "Envelope format and version details for transport.\nNo codecs installed.\n"
        )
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
            self.assertEqual(self.ask(query=query).status, "ok")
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

    def test_question_finds_verified_declaration_caller_and_indirect_test(self):
        for query in (
            "payout rounding billing",
            "How are payouts rounded in billing?",
            "payout round amount",
        ):
            with self.subTest(query=query):
                result = self.ask(
                    query=query, task="understand", detail="implementation"
                )
                self.assertEqual(result.status, "ok")
                primary = result.items[0]
                self.assertTrue(primary["name"].endswith(".payout_round_amount"))
                self.assertEqual(primary["confidence"], "name match")
                self.assertTrue(primary["source_complete"])
                self.assertIn("return units * step", primary["source"])
                caller = next(
                    item for item in result.items if item["group"] == "caller"
                )
                self.assertEqual(caller["site"], "billing/quotes.py:5")
                self.assertEqual(caller["via"][-1], primary["name"])
                test = next(item for item in result.items if item["group"] == "test")
                self.assertEqual(test["confidence"], "inferred")
                self.assertFalse(test["source_complete"])
                self.assertEqual(test["via"][-2:], caller["via"])
                self.assertNotIn("Migration proposal", result.render())

    def test_short_symbol_answer_includes_numbered_test_and_setting(self):
        for as_json in (False, True):
            result = self.ask(as_json, symbol="payout_round_amount", task="understand")
            primary, caller, test, setting = result.items
            self.assertEqual(primary["detail"], "implementation")
            self.assertIn("return units * step", primary["source"])
            self.assertIn("Policy.payout_round_step", caller["source"])
            self.assertIn("payout_round_step: int = 25", setting["source"])
            self.assertEqual(setting["confidence"], "candidate")
            self.assertNotIn("via", setting)
            self.assertIn("5     (12, 0), (13, 25), (38, 50),", result.render())
            self.assertIn("36     assert actual == expected", result.render())
            lines = (self.root / "tests/test_billing.py").read_text().splitlines()
            self.assertEqual(
                test["source"].splitlines(), [lines[i - 1] for i in test["lines"]]
            )
            self.assertNotIn(15, test["lines"])
            reopened = self.ask(as_json, ref=test["ref"], detail="implementation")
            self.assertEqual(reopened.items[0]["source"], "\n".join(lines[3:]))

    def test_automatic_evidence_does_not_displace_explicit_groups(self):
        result = self.ask(
            symbol="payout_round_amount",
            task="understand",
            include=["definition", "references"],
        )
        self.assertEqual([e["group"] for e in result.items], ["definition"])
        self.assertIn("No resolved references", result.render())
        self.assertNotIn("payout_round_step", result.render())

    def test_do_not_traverse_ties_unrelated_words_or_product_questions(self):
        for query in (
            "lookup profile",
            "payout rounding admin settings",
            "billing payout unknown other nothing completely unrelated",
        ):
            with self.subTest(query=query):
                result = self.ask(query=query, task="understand")
                self.assertFalse(any("via" in item for item in result.items))
                self.assertNotIn("definition", {item["group"] for item in result.items})
        choices = self.ask(query="lookup profile", task="understand")
        self.assertEqual(
            {item["name"] for item in choices.items},
            {"other.identity.lookup_profile", "other.accounts.lookup_profile"},
        )
        guide = self.ask(query="payout rounding admin settings", task="understand")
        self.assertIn("without a restart", guide.items[0]["source"])

    def test_discovery_scope_and_explicit_groups(self):
        known = self.ask(
            query="payout rounding billing", include=["callers"], path="billing"
        )
        self.assertEqual([s["group"] for s in known.items], ["anchor", "caller"])
        other = self.ask(query="payout rounding billing", path="other")
        self.assertEqual(other.status, "no_match")
        self.assertNotIn("quotes.py", other.render())

    def test_name_index_does_not_depend_on_full_text_search(self):
        with patch.object(IndexReader, "_can_read_fts", return_value=False):
            result = self.ask(
                query="wallet balance cents", task="understand", detail="implementation"
            )
            self.assertIn("walletBalanceCents", result.items[0]["source"])

    def test_auto_search_uses_the_same_names_and_exact_sites(self):
        name = self.runtime.search_code(
            self.root, "payout rounding billing"
        ).ranked_results[0]
        self.assertIn("return units * step", name.snippet)
        hits = self.runtime.search_code(self.root, "trace_label").ranked_results
        self.assertEqual([hit.start_line for hit in hits], [2, 4])
        self.assertTrue(all(hit.evidence == "literal" for hit in hits))
        self.assertEqual(
            self.runtime.search_code(self.root, "missing_trace_label").ranked_results,
            [],
        )

    def test_multiple_identifiers_preserve_both_definitions_without_traversal(self):
        result = self.ask(
            query="writeEnvelope openEnvelope formats transport",
            path="formats",
            task="understand",
        )
        self.assertTrue(all(item["group"] == "match" for item in result.items))
        self.assertFalse(any("via" in item for item in result.items))
        self.assertIn("def writeEnvelope", result.render())
        self.assertIn("def openEnvelope", result.render())
        self.assertIn("formats/client.py", result.render())

    def test_keyword_lookup_distinguishes_path_support_and_missing_identifiers(self):
        result = self.ask(
            query="writeEnvelope openEnvelope formats", task="test", path="formats"
        )
        first = result.items[0]
        self.assertIn("formats/test_write_envelope.py:", first["location"])
        self.assertEqual(first["confidence"], "path match")
        self.assertNotIn("source", first)
        self.assertNotIn("via", first)
        missing = self.ask(
            query="zipEnvelope zipFormat version transport", path="formats"
        )
        self.assertEqual(missing.status, "no_match")

    def test_natural_question_does_not_collapse_into_a_keyword_list(self):
        result = self.ask(
            query="How are payouts rounded for different amounts during billing?",
            task="understand",
        )
        self.assertIn("return units * step", result.render())
