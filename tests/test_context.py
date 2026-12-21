import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core.cancellation import OperationCancelledError
from app.core.config import Settings
from app.core.context import ContextRequest, estimate
from app.core.runtime import build_runtime
from app.indexing.graph_provider import ProviderError
from app.indexing.snapshot import scan
from benchmarks.fixtures.repository import create


class ContextTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = create(self.base / "repo", "python")
        self.runtime = build_runtime(
            Settings(data_dir=self.base / "data", allowed_roots=[self.base])
        )

    def ask(self, as_json=False, root=None, **arguments):
        request = ContextRequest(repository=str(root or self.root), **arguments)
        result = self.runtime.context(request, as_json=as_json)
        self.assertTrue(result.fits(request.budget, as_json), result.render(as_json))
        if as_json:
            serialized = result.render(True) + "\n"
            self.assertEqual(
                json.loads(serialized)["estimated_tokens"], estimate(serialized)
            )
        return result

    def test_validate_exactly_one_anchor_and_limits(self):
        invalid = [
            {},
            {"symbol": " "},
            {"symbol": "x", "query": "y"},
            {"at": "x:0"},
            {"symbol": "x", "budget": 127},
            {"query": "x", "budget": 8193},
            {"symbol": "x", "budget": True},
            {"symbol": "x", "task": "guess"},
            {"symbol": "x", "include": ["everything"]},
            {"symbol": "x", "include": []},
            {"symbol": "x", "untracked": True},
            {"symbol": "x", "expand": "return_value"},
            {"ref": "x", "expand": "unsupported"},
            {"ref": "x", "expand": "call_arguments", "include": ["tests"]},
            {"ref": "x", "expand": "call_arguments", "detail": "excerpt"},
            {"queries": ["one"]},
            {"queries": ["one", "   "]},
            {"queries": ["one", "two"], "query": "three"},
            {"queries": ["one", "two"], "cursor": "old"},
            {"queries": ["one", "two"], "delta_from": "old"},
            {"queries": ["one", "two"], "budget": 303},
            {"queries": ["one"] * 6},
        ]
        for item in invalid:
            with self.subTest(item=item), self.assertRaises(ValueError):
                ContextRequest(**item)

    def test_batch_uses_one_reader_and_rechecks_content_on_next_request(self):
        self.runtime.index_repository(self.root)
        options = dict(
            queries=["pricing.discount", "unknown_name"], detail="implementation"
        )
        with patch("app.indexing.service.scan", wraps=scan) as verify:
            result = self.ask(**options)
            self.assertEqual(verify.call_count, 1)
        self.assertEqual(result.status, "partial")
        self.assertEqual([r.status for r in result.results], ["ok", "no_match"])
        self.assertIn("return total - 5", result.render())
        path = self.root / "pricing.py"
        old = path.stat()
        path.write_text(path.read_text().replace("total - 5", "total - 7"))
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
        refreshed = self.ask(**options)
        self.assertIn("return total - 7", refreshed.render())
        self.assertNotIn("total - 5", refreshed.render())

    def test_batch_partitioning_limits_and_individual_cursors(self):
        (self.root / "repeated.py").write_text("value = repeat_me\n" * 75)
        for as_json in (True, False):
            result = self.ask(
                as_json,
                queries=[
                    "repeat_me",
                    "pricing.discount",
                    "checkout.checkout",
                    "discount",
                    "missing_id",
                ],
                budget=688,
            )
            self.assertEqual(result.budget_each, 128)
            self.assertEqual(len(result.results), 5)
            self.assertTrue(result.results[0].cursor)
            for r in result.results:
                self.assertTrue(r.fits(128, as_json))
            next_page = self.ask(
                as_json,
                query="repeat_me",
                cursor=result.results[0].cursor,
                budget=result.budget_each,
            )
            self.assertNotEqual(next_page.status, "stale")
            self.assertEqual(
                next_page.items[0]["lines"][0],
                result.results[0].items[-1]["lines"][-1] + 1,
            )
            self.assertEqual(
                self.ask(
                    as_json,
                    query="discount",
                    cursor=result.results[0].cursor,
                    budget=128,
                ).status,
                "stale",
            )

    def test_reject_escape_before_scanning(self):
        with patch("app.indexing.indexer.scan", side_effect=AssertionError):
            for location in (
                "../outside.py:1",
                "/tmp/file.py:1",
                r"C:\x.py:2",
                "dir/../../outside.py:2",
            ):
                with self.subTest(location=location), self.assertRaises(ValueError):
                    self.ask(at=location)
        self.assertFalse((self.base / "data").exists())

    def test_auto_signature_direct_site_and_test_path(self):
        result = self.ask(
            symbol="pricing.discount",
            task="refactor",
            include=["definition", "callers", "tests"],
            budget=800,
        )
        definition, caller, test = result.items
        self.assertEqual(definition["source"], "def discount(total):")
        self.assertEqual(caller["site"], "checkout.py:4")
        self.assertEqual(caller["confidence"], "explicit")
        self.assertEqual(
            test["via"],
            ["tests.test_checkout.test_total", "checkout.checkout", "pricing.discount"],
        )
        self.assertEqual(test["confidence"], "inferred")
        self.assertNotIn("display", result.render())

    def test_short_names_do_not_expand_or_merge(self):
        result = self.ask(symbol="discount", task="refactor")
        self.assertEqual(result.status, "ambiguous")
        self.assertEqual(
            [hit["location"] for hit in result.items],
            ["display.py:1-2", "pricing.py:1-2"],
        )
        self.assertTrue(all(hit["group"] == "alternative" for hit in result.items))

    def test_scope_only_restricts_anchor_and_include_overrides_preset(self):
        result = self.ask(
            symbol="discount", path="pricing.py", task="test", include=["callers"]
        )
        self.assertEqual([item["group"] for item in result.items], ["anchor", "caller"])
        self.assertEqual(result.items[1]["site"], "checkout.py:4")
        self.assertNotIn("test_total", result.render())

    def test_location_targets_smallest_scope_and_correct_direction(self):
        answer = self.ask(at="checkout.py:4", include=["callees"])
        self.assertEqual(
            [entry["name"] for entry in answer.items],
            ["checkout.checkout", "pricing.discount"],
        )
        self.assertEqual(answer.items[1]["site"], "checkout.py:4")
        self.assertNotIn("test_total", answer.render())

    def test_fuzzy_and_negative_inputs_do_not_expand(self):
        typo = self.ask(symbol="discont", task="refactor")
        self.assertEqual(typo.status, "partial")
        self.assertFalse(any(item.get("via") for item in typo.items))
        missing = self.ask(symbol="ImaginaryService.never_existed", task="test")
        self.assertEqual(missing.status, "no_match")
        self.assertEqual(missing.items, [])

    def test_implementation_reopens_without_implicit_suppression(self):
        first = self.ask(symbol="pricing.discount", detail="signature")
        handle = first.items[0]["ref"]
        for _ in range(2):
            second = self.ask(ref=handle, detail="implementation")
            self.assertIn("return total - 5", second.render())
            self.assertIsNone(second.receipt)
            self.assertEqual(
                second.data(), self.ask(ref=handle, expand="implementation").data()
            )

    def test_focused_references_revalidate_file_and_path(self):
        handle = self.ask(at="pricing.py:2").items[0]["ref"]
        request = {"ref": handle, "expand": "return_value"}
        self.assertIn("return total - 5", self.ask(**request).render())
        self.assertEqual(self.ask(**request, path="checkout.py").status, "stale")
        self.assertEqual(
            self.ask(ref=handle, expand="error_handling").status, "no_match"
        )
        (self.root / "pricing.py").write_text(
            "def discount(total):\n    return total - 7\n"
        )
        self.assertEqual(self.ask(**request).status, "stale")

    def test_tight_focus_never_substitutes_an_unrelated_outline(self):
        (self.root / "payments.py").write_text(
            "def price():\n    def helper():\n        pass\n    return '"
            + "x" * 2000
            + "'\n"
        )
        ref = self.ask(symbol="price").items[0]["ref"]
        tight = self.ask(ref=ref, expand="return_value", budget=128)
        self.assertEqual(tight.status, "partial")
        self.assertEqual(tight.items[0]["detail"], "location")
        self.assertNotIn("helper", tight.render())
        self.assertIn("return 'xxx", self.ask(ref=ref, expand="return_value").render())
        page = self.ask(ref=ref, expand="implementation", budget=128)
        self.assertTrue(page.cursor)
        self.assertFalse(page.items[0]["source_complete"])

    def test_opaque_handles_are_bound_to_the_worktree_and_current_symbol(self):
        handle = self.ask(symbol="pricing.discount").items[0]["ref"]
        other = create(self.base / "other", "python")
        self.assertEqual(self.ask(root=other, ref=handle).status, "stale")
        (self.root / "pricing.py").rename(self.root / "sales.py")
        self.assertEqual(self.ask(ref=handle).status, "stale")
        self.assertIn("sales.py", self.ask(symbol="sales.discount").render())

    def test_text_block_references_revalidate_digest(self):
        guide = self.root / "README.md"
        guide.write_text("# Pricing\nSpecial rebate rules.\n")
        item = self.ask(query="rebate").items[0]
        self.assertEqual(item["location"], "README.md:1-2")
        self.assertIn(
            "rebate", self.ask(ref=item["ref"], detail="implementation").render()
        )
        guide.write_text("Different text\n")
        self.assertEqual(self.ask(ref=item["ref"]).status, "stale")

    def test_full_name_wins_over_a_suffix_in_another_package(self):
        nested = self.root / "other"
        nested.mkdir()
        (nested / "pricing.py").write_text("def discount(total): return total - 9\n")
        answer = self.ask(symbol="pricing.discount", detail="implementation")
        self.assertEqual(len(answer.items), 1)
        self.assertIn("return total - 5", answer.render())
        self.assertEqual(self.ask(symbol="discount").status, "ambiguous")

    def test_old_overload_references_never_follow_a_reassigned_ordinal(self):
        path = self.root / "pricing.py"
        first = "def quote(price: int): return 1\n"
        second = "def quote(price: str): return 2\n"
        path.write_text(first + second)
        choices = self.ask(symbol="pricing.quote")
        self.assertEqual(choices.status, "ambiguous")
        self.assertEqual(len(choices.items), 2)
        ref = choices.items[0]["ref"]
        self.assertIn("return 1", self.ask(ref=ref, detail="implementation").render())
        path.write_text(second + first)
        self.assertEqual(self.ask(ref=ref).status, "stale")
        path.write_text(second)
        self.assertEqual(self.ask(ref=ref).status, "stale")
        self.assertIn(
            "return 2",
            self.ask(symbol="pricing.quote", detail="implementation").render(),
        )

    def test_minimum_budget_oversize_and_complete_paged_reopen(self):
        root = create(self.base / "large", "large")
        for as_json in [True, False]:
            first = self.ask(
                as_json, root, symbol="Big", detail="implementation", budget=128
            )
            item = first.items[0]
            self.assertEqual(item["location"], "big.py:1-1601")
            self.assertTrue(item["reduced"])
            self.assertNotIn("method_799", first.render(as_json))
            chunks = []
            cursor = None
            while True:
                page = self.ask(
                    as_json,
                    root,
                    ref=item["ref"],
                    detail="implementation",
                    budget=3000,
                    cursor=cursor,
                )
                chunks.append(page.items[0]["source"])
                final_line = page.items[0]["range"].rsplit(":", 1)[1].split("-")[-1]
                self.assertNotIn(f"\n{int(final_line) + 1} ", page.render())
                self.assertLess(len(chunks), 10)
                cursor = page.cursor
                if not cursor:
                    break
            self.assertEqual(
                "".join(chunks), (root / "big.py").read_text().rstrip("\n")
            )

    def test_unicode_long_lines_and_controls_are_bounded(self):
        (self.root / "special.py").write_text(
            "def mixed():\n    return '" + "界🙂" * 2000 + "\x1b'\n"
        )
        for as_json in [True, False]:
            for budget in [128, 200, 800, 8192]:
                result = self.ask(
                    as_json, symbol="mixed", budget=budget, detail="implementation"
                )
                self.assertIn("special.py", result.render(as_json))
                self.assertNotIn("\x1b", result.render(as_json))
                self.assertLessEqual(len(result.render(as_json).encode()), 65536)

    def test_cursor_does_not_cross_queries_or_generations(self):
        for i in range(12):
            (self.root / f"more{i}.py").write_text(
                "def discount(total):\n    return total\n"
            )
        first = self.ask(symbol="discount", budget=128)
        self.assertIsNotNone(first.cursor)
        next_page = self.ask(symbol="discount", budget=128, cursor=first.cursor)
        self.assertFalse(
            {item["ref"] for item in first.items}
            & {item["ref"] for item in next_page.items}
        )
        self.assertEqual(
            self.ask(symbol="checkout", budget=128, cursor=first.cursor).status, "stale"
        )
        (self.root / "pricing.py").write_text(
            "def discount(total):\n    return total+1\n"
        )
        self.assertEqual(
            self.ask(symbol="discount", budget=128, cursor=first.cursor).status, "stale"
        )

    def test_overflow_retains_reference(self):
        nested = self.root
        for _ in range(4):
            nested = nested / ("z" * 128)
            nested.mkdir()
        (nested / "example.py").write_text("def special():\n    return 123\n")
        for as_json in (True, False):
            result = self.ask(as_json, symbol="special", budget=128)
            self.assertEqual(result.status, "overflow")
            full = self.ask(
                as_json,
                ref=result.items[0]["ref"],
                detail="implementation",
                budget=2000,
            )
            self.assertIn("return 123", full.render(as_json))

    def test_no_reextraction_or_global_graph_load_on_warm_query(self):
        self.ask(symbol="pricing.discount", task="test")
        with (
            patch.object(
                self.runtime.index_service.provider,
                "extract",
                side_effect=AssertionError,
            ),
            patch(
                "app.storage.database.IndexReader.manifest", side_effect=AssertionError
            ),
        ):
            self.assertIn(
                "test_total", self.ask(symbol="pricing.discount", task="test").render()
            )

    def test_unavailable_provider_and_cancel(self):
        with patch.object(
            self.runtime.index_service.provider,
            "extract",
            side_effect=ProviderError("fixture failure"),
        ):
            self.assertEqual(self.ask(symbol="pricing.discount").status, "unavailable")
        with self.assertRaises(OperationCancelledError):
            self.runtime.context(
                ContextRequest(symbol="x"), cancellation_callback=lambda: True
            )

    def test_weak_queries_focus_real_matching_lines_and_vary_paths(self):
        (self.root / "first.py").write_text(
            "def calculate():\n"
            + "    value = 0\n" * 30
            + "    return promo_lookup(value)\n\n"
            + "def again():\n    return promo_lookup(3)\n"
        )
        (self.root / "other.py").write_text("cache = promo_lookup(5)\n")
        result = self.ask(query="promo_lookup", budget=700)
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(result.items), 2)
        self.assertEqual(
            {r["location"].split(":")[0] for r in result.items},
            {"first.py", "other.py"},
        )
        self.assertTrue(all("promo_lookup" in r["source"] for r in result.items))
        self.assertFalse(any(r.get("via") for r in result.items))

    def test_unindexed_frame_suggests_text_recovery(self):
        result = self.ask(at="pricing.py:400")
        self.assertEqual(result.status, "no_match")
        self.assertIn("text query", result.render())

    def test_test_query_labels_filename_hint_without_a_call_path(self):
        (self.root / "source.py").write_text("value = 'basket note'\n")
        (self.root / "tests/test_offer.py").write_text(
            "def test_discount():\n    assert 'basket note'\n"
        )
        result = self.ask(query="basket note", task="test")
        self.assertIn("tests/test_offer.py", result.items[0]["location"])
        self.assertEqual(result.items[0]["confidence"], "test path heuristic")
        self.assertTrue(
            all(item["group"] == "match" and "via" not in item for item in result.items)
        )
