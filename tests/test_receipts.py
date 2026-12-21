import concurrent.futures
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core.cancellation import OperationCancelledError
from app.core.config import Settings
from app.core.context import ContextRequest
from app.core.runtime import build_runtime
from app.storage.receipts import MAX_ANCESTRY, TTL_SECONDS, Coverage, ReceiptStore
from benchmarks.fixtures.repository import create, git


class ReceiptStoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.store = ReceiptStore(self.base, capacity=2)
        self.entry = Coverage(
            "key", "body", "relation", "implementation", 0, 2, "content"
        )

    def test_private_permissions_token_hash_and_clear(self):
        token = "x" * 24
        self.store.issue("scope", token, None, [self.entry])
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.store.path.parent.stat().st_mode & 0o777, 0o700)
        self.assertNotIn(token.encode(), self.store.path.read_bytes())
        self.assertEqual(self.store.lookup("different", token), (None, []))
        self.assertEqual(self.store.lookup("scope", token)[1], [self.entry])
        self.store.clear()
        self.assertEqual(self.store.lookup("scope", token), (None, []))

    def test_expiration_counts_from_last_access(self):
        token = "t" * 24
        with patch("app.storage.receipts.time.time", return_value=100):
            self.store.issue("scope", token, None, [self.entry])
        for when in (100 + TTL_SECONDS - 1, 100 + TTL_SECONDS + 1):
            with patch("app.storage.receipts.time.time", return_value=when):
                self.assertEqual(self.store.lookup("scope", token)[1], [self.entry])
        with patch(
            "app.storage.receipts.time.time", return_value=101 + 2 * TTL_SECONDS
        ):
            self.assertIsNone(self.store.lookup("scope", token)[0])

    def test_eviction_and_bounded_ancestry(self):
        for token in "abc":
            self.store.issue("scope", token * 24, None, [self.entry])
        self.assertIsNone(self.store.lookup("scope", "a" * 24)[0])
        self.assertIsNotNone(self.store.lookup("scope", "c" * 24)[0])
        long = ReceiptStore(self.base, capacity=MAX_ANCESTRY + 10)
        parent = None
        for i in range(MAX_ANCESTRY + 2):
            token = str(i).zfill(24)
            long.issue("scope", token, parent, [self.entry])
            parent, items = long.lookup("scope", token)
        self.assertEqual(len(items), MAX_ANCESTRY)

    def test_refuse_symlink_hardlink_and_permissive_store(self):
        self.store.path.parent.mkdir(mode=0o700)
        other = self.base / "sentinel"
        other.write_bytes(b"do not modify")
        self.store.path.symlink_to(other)
        with self.assertRaises(OSError):
            self.store.clear()
        self.store.path.unlink()
        os.link(other, self.store.path)
        with self.assertRaises(OSError):
            self.store.clear()
        self.store.path.unlink()
        self.store.path.touch()
        self.store.path.chmod(0o644)
        with self.assertRaises(OSError):
            self.store.clear()
        self.assertEqual(other.read_bytes(), b"do not modify")


class ReuseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = create(self.base / "repo", "python")
        self.settings = Settings(
            reuse=True, allowed_roots=[self.base], data_dir=self.base / "private"
        )
        self.runtime = build_runtime(self.settings)
        self.store = ReceiptStore(self.settings.data_dir)
        self.file = self.root / "pricing.py"

    def ask(
        self,
        parent=None,
        *,
        client="api",
        root=None,
        runtime=None,
        as_json=False,
        **kwargs,
    ):
        options = {"detail": "implementation", **kwargs}
        if not set(options).intersection({"symbol", "at", "ref", "query", "diff"}):
            options["symbol"] = "pricing.discount"
        request = ContextRequest(
            repository=str(root or self.root), delta_from=parent, **options
        )
        result = (runtime or self.runtime).context(
            request, as_json=as_json, recipient=client
        )
        self.assertTrue(result.fits(request.budget, as_json), result.render(as_json))
        return result

    def test_cli_safe_receipt_even_if_random_part_starts_with_dash(self):
        # Six high bits of 111110 encode as '-' in URL-safe base64.
        with patch("secrets.token_bytes", side_effect=lambda size: b"\xf8" * size):
            receipt = self.ask().receipt
        self.assertRegex(receipt, r"^r-[A-Za-z0-9_-]{22}$")
        self.assertTrue(self.ask(receipt).items[0]["unchanged"])

    def test_disabled_path_is_stateless_and_unknown_receipt_is_fresh(self):
        disabled = build_runtime(self.settings.model_copy(update={"reuse": False}))
        answer = self.ask("bad", runtime=disabled)
        self.assertIsNone(answer.receipt)
        self.assertFalse(self.store.path.parent.exists())
        self.assertIn("total - 5", self.ask("not-a-registered-token").render())

    def test_repeated_source_explicit_reopen_lower_detail_and_compaction(self):
        first = self.ask(task="refactor")
        self.assertTrue(first.receipt)
        self.assertIn("total - 5", first.render())
        repeated = self.ask(first.receipt, task="refactor")
        self.assertTrue(all(e["unchanged"] for e in repeated.items))
        self.assertFalse(any("source" in e for e in repeated.items))
        self.assertNotEqual(repeated.receipt, first.receipt)
        self.assertTrue(
            self.ask(repeated.receipt, detail="signature").items[0]["unchanged"]
        )
        reopened = self.ask(first.receipt, ref=repeated.items[0]["ref"])
        self.assertIn("total - 5", reopened.render())
        self.assertIn("total - 5", self.ask().render())
        self.assertTrue(self.ask(first.receipt).items[0]["unchanged"])

    def test_earlier_signature_or_limited_page_never_suppresses_implementation(self):
        signature = self.ask(detail="signature")
        self.assertNotIn("total - 5", signature.render())
        self.assertIn("return total - 5", self.ask(signature.receipt).render())
        big = create(self.base / "oversized", "large")
        small = self.ask(root=big, symbol="Big", budget=128, as_json=True)
        self.assertNotEqual(small.items[0]["detail"], "implementation")
        expanded = self.ask(
            small.receipt, root=big, ref=small.items[0]["ref"], budget=600
        )
        self.assertTrue(expanded.cursor)
        self.assertIn("method_", expanded.render())
        later = self.ask(expanded.receipt, root=big, symbol="Big", budget=512)
        self.assertNotIn("unchanged", later.render())
        self.assertIsNotNone(later.items[0].get("source"))

    def test_excerpt_only_covers_a_signature_it_actually_contains(self):
        self.file.write_text(
            "def discount(total):\n" + "    total += 1\n" * 10 + "    return total\n"
        )
        head = self.ask(detail="excerpt")
        self.assertTrue(
            self.ask(head.receipt, detail="signature").items[0]["unchanged"]
        )
        tail = self.ask(at="pricing.py:10", detail="excerpt")
        self.assertIn(
            "def discount", self.ask(tail.receipt, detail="signature").render()
        )

    def test_overlapping_windows_reuse_only_displayed_lines_across_parents(self):
        self.file.write_text(
            "def discount(total):\n"
            + "".join(f"    total -= {n}\n" for n in range(2, 20))
            + "    return total\n"
        )
        first = self.ask(at="pricing.py:4", detail="excerpt")
        self.assertEqual(first.items[0]["range"], "pricing.py:2-8")
        second = self.ask(first.receipt, at="pricing.py:9", detail="excerpt")
        self.assertEqual(second.items[0]["range"], "pricing.py:9-13")
        self.assertIn("9     total -= 9", second.render())
        self.assertNotIn("total -= 8", second.render())
        self.assertTrue(second.items[0]["delta"])
        self.assertFalse(second.items[0]["source_complete"])
        combined = self.ask(second.receipt, at="pricing.py:6", detail="excerpt")
        self.assertTrue(combined.items[0]["unchanged"])
        self.assertNotIn("source", combined.items[0])
        self.assertIn(
            "total -= 8",
            self.ask(combined.receipt, ref=second.items[0]["ref"]).render(),
        )
        self.assertIn(
            "total -= 8",
            self.ask(
                second.receipt, at="pricing.py:9", detail="excerpt", client="other"
            ).render(),
        )
        automatic = self.ask(second.receipt, task="understand", detail="auto")
        self.assertEqual(automatic.items[0]["detail"], "excerpt")
        self.assertNotIn("total -= 8", automatic.items[0]["source"])
        self.assertIn("total -= 14", automatic.items[0]["source"])
        self.assertIn(
            "total -= 8", self.ask(second.receipt, detail="implementation").render()
        )

    def test_sparse_excerpts_preserve_gaps_and_recheck_body(self):
        text = (
            "def discount(total):\n" + "    total -= 1\n" * 6 + "    if total < 0:\n"
            "        return 0\n" + "    total += 2\n" * 30 + "    return total\n"
        )
        self.file.write_text(text)
        sparse = self.ask(task="understand", detail="auto")
        self.assertEqual(sparse.items[0]["lines"], [1, 2, 3, 4, 8, 9, 40])
        nearby = dict(at="pricing.py:8", detail="excerpt", as_json=True)
        fill = self.ask(sparse.receipt, **nearby)
        self.assertEqual(fill.items[0]["lines"], [6, 7, 10, 11, 12])
        self.assertIn("10     total += 2", fill.render())
        self.assertNotIn("return 0", fill.render())
        self.assertTrue(self.ask(fill.receipt, **nearby).items[0]["unchanged"])
        self.file.write_text(text.replace("return 0", "return -1"))
        changed = self.ask(fill.receipt, **nearby)
        self.assertIn("return -1", changed.render())
        self.assertNotIn("delta", changed.items[0])

    def test_partial_line_never_suppresses_an_excerpt_or_signature(self):
        self.file.write_text(
            "def discount(total): return total  # " + "x" * 3000 + "\n"
        )
        ref = self.ask(detail="location").items[0]["ref"]
        page = self.ask(ref=ref, budget=128)
        self.assertTrue(page.cursor)
        for detail in ("excerpt", "signature"):
            self.assertIn(
                "def discount", self.ask(page.receipt, detail=detail).render()
            )

    def test_edit_to_other_source_on_the_same_line_is_visible(self):
        self.file.write_text("def discount(total): return total - 1  # old price\n")
        first = self.ask()
        self.file.write_text("def discount(total): return total - 1  # updated price\n")
        self.assertIn("updated price", self.ask(first.receipt).render())

    def test_moved_line_changed_body_and_revert(self):
        initial = self.ask()
        self.file.write_text("# moved\n\n" + self.file.read_text())
        moved = self.ask(initial.receipt)
        self.assertEqual(moved.items[0]["location"], "pricing.py:3-4")
        self.assertTrue(moved.items[0]["unchanged"])
        self.file.write_text("def discount(total):\n    return total - 3\n")
        changed = self.ask(moved.receipt)
        self.assertIn("total - 3", changed.render())
        self.file.write_text("def discount(total):\n    return total - 5\n")
        self.assertIn("total - 5", self.ask(changed.receipt).render())
        self.file.unlink()
        deleted = self.ask(changed.receipt, diff="worktree")
        self.assertIn("pricing.discount deleted", deleted.render())

    def test_new_caller_new_test_and_changed_call_site(self):
        first = self.ask(task="refactor")
        (self.root / "cart.py").write_text(
            "from pricing import discount\ndef new_cart(n):\n    return discount(n)\n"
        )
        (self.root / "tests/test_sale.py").write_text(
            "from pricing import discount\ndef test_sale():\n    assert discount(5) == 0\n"
        )
        (self.root / "checkout.py").write_text(
            "from pricing import discount\n\ndef checkout(total):\n    return 1 + discount(total)\n"
        )
        changes = self.ask(first.receipt, task="refactor")
        self.assertTrue(changes.items[0]["unchanged"])
        self.assertIn("return discount(n)", changes.render())
        self.assertIn("1 + discount(total)", changes.render())
        self.assertIn("test_sale", changes.render())
        self.assertIn("cart.py:3", changes.render())

    def test_other_root_scopes_and_branch_switch_never_suppress(self):
        first = self.ask()
        other = self.base / "linked"
        git(self.root, "worktree", "add", "-q", "-b", "second", str(other))
        for opts in (
            {"root": other},
            {"client": "another-client"},
            {
                "runtime": build_runtime(
                    self.settings.model_copy(update={"recipient": "someone"})
                )
            },
            {
                "runtime": build_runtime(
                    self.settings.model_copy(update={"allowed_roots": [self.root]})
                )
            },
        ):
            self.assertIn("total - 5", self.ask(first.receipt, **opts).render())
        git(self.root, "switch", "-q", "-c", "different")
        self.assertIn("total - 5", self.ask(first.receipt).render())
        same_branch = self.ask()
        git(self.root, "commit", "--allow-empty", "-qm", "test: new head")
        self.assertIn("total - 5", self.ask(same_branch.receipt).render())
        new_head = self.ask()
        self.file.chmod((self.file.stat().st_mode & 0o777) ^ 0o100)
        self.assertIn("total - 5", self.ask(new_head.receipt).render())

    def test_concurrent_children_are_immutable_and_independent(self):
        first = self.ask()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            children = list(pool.map(lambda _: self.ask(first.receipt), range(4)))
        self.assertEqual(len({child.receipt for child in children}), 4)
        self.assertTrue(all(c.items[0]["unchanged"] for c in children))
        for child in children:
            self.assertTrue(self.ask(child.receipt).items[0]["unchanged"])
        self.assertIn("return total - 5", self.ask().render())

    def test_no_snippets_prompts_or_plain_identifiers_in_store(self):
        first = self.ask()
        content = self.store.path.read_bytes()
        for fragment in (
            "pricing",
            "total - 5",
            "def discount",
            str(self.root),
            first.receipt,
        ):
            self.assertNotIn(fragment.encode(), content)
        db = self.runtime.resolver.resolve(self.root).database_path
        old = db.read_bytes()
        self.store.clear()
        self.assertIn("return total - 5", self.ask(first.receipt).render())
        self.assertEqual(db.read_bytes(), old)

    def test_unknown_ambiguous_or_discarded_items_are_not_seen(self):
        prior = self.ask()
        ambiguous = self.ask(prior.receipt, symbol="discount")
        self.assertEqual(ambiguous.status, "ambiguous")
        self.assertNotIn("unchanged", ambiguous.render())
        answer = self.ask(task="refactor", budget=128, as_json=True)
        self.assertTrue(answer.cursor)
        expanded = self.ask(answer.receipt, task="refactor", budget=1600)
        self.assertIn("return discount(total)", expanded.render())
        self.assertIn("assert checkout(20)", expanded.render())

    def test_receipt_failure_and_cancellation_do_not_silently_suppress(self):
        first = self.ask()
        with patch.object(ReceiptStore, "issue", side_effect=OSError("disk full")):
            result = self.ask(first.receipt)
        self.assertIsNone(result.receipt)
        self.assertIn("return total - 5", result.render())
        with patch.object(ReceiptStore, "issue", side_effect=OperationCancelledError):
            with self.assertRaises(OperationCancelledError):
                self.ask(first.receipt)
        self.assertIn("return total - 5", self.ask().render())

    def test_tiny_reuse_json_and_plain_output_still_fit(self):
        for as_json in (False, True):
            for size in (128, 129, 145, 180, 240, 500, 8192):
                first = self.ask(task="refactor", budget=size, as_json=as_json)
                self.ask(first.receipt, task="refactor", budget=size, as_json=as_json)

    def test_git_review_does_not_hide_a_new_hunk(self):
        self.file.write_text("def discount(total):\n    return total - 9\n")
        first = self.ask(diff="worktree", detail="excerpt")
        again = self.ask(first.receipt, diff="worktree", detail="excerpt")
        self.assertTrue(again.items[0]["unchanged"])
        self.file.write_text("def discount(total):\n    return total - 6\n")
        edited = self.ask(again.receipt, diff="worktree", detail="excerpt")
        self.assertIn("return total - 6", edited.render())
