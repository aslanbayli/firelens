import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core.config import Settings
from app.core.context import ContextRequest
from app.core.runtime import build_runtime
from app.search.review import _hunks
from benchmarks.fixtures.repository import SCENARIOS, create, git, mutate


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = create(self.base / "repo", "python")
        self.runtime = build_runtime(
            Settings(allowed_roots=[self.base], data_dir=self.base / "indexes")
        )

    def ask(self, root=None, as_json=False, **kwargs):
        request = ContextRequest(repository=str(root or self.root), **kwargs)
        result = self.runtime.context(request, as_json=as_json)
        self.assertTrue(result.fits(request.budget, as_json))
        return result

    def test_review_and_expansion_bind_to_correct_snapshot(self):
        for step in SCENARIOS["staged"]["steps"]:
            mutate(self.root, step)
        staged = self.ask(diff="staged", detail="excerpt")
        working = self.ask(diff="worktree", detail="excerpt")
        for result, value, unexpected, view in (
            (staged, 4, 3, "staged"),
            (working, 3, 4, "worktree"),
        ):
            with self.subTest(view=view):
                self.assertIn("-    return total - 5", result.render())
                self.assertIn(f"+    return total - {value}", result.render())
                self.assertNotIn(f"total - {unexpected}", result.render())
                self.assertTrue(all(item["snapshot"] == view for item in result.items))
                answer = self.ask(ref=result.items[0]["ref"], detail="implementation")
                self.assertIn(f"total - {value}", answer.render())
                self.assertNotIn("total - 5", answer.render())
        (self.root / "pricing.py").write_text("def discount(total): return 99\n")
        self.assertEqual(self.ask(ref=working.items[0]["ref"]).status, "stale")
        self.assertIn(
            "total - 4",
            self.ask(ref=staged.items[0]["ref"], detail="implementation").render(),
        )
        git(self.root, "add", "pricing.py")
        self.assertEqual(self.ask(ref=staged.items[0]["ref"]).status, "stale")

    def test_deleted_target_and_caller_are_historical(self):
        (self.root / "pricing.py").unlink()
        result = self.ask(diff="worktree")
        self.assertEqual(result.items[0]["action"], "deleted")
        self.assertTrue(all(item["snapshot"] == "HEAD" for item in result.items))
        self.assertIn("HEAD caller checkout.py:4", result.render())
        self.assertIn(
            "test_total → checkout.checkout → pricing.discount", result.render()
        )
        self.assertIn(
            "HEAD definition pricing.py:1-2",
            self.ask(ref=result.items[0]["ref"]).render(),
        )
        self.assertNotIn(
            "total - 5",
            self.ask(symbol="pricing.discount", detail="implementation").render(),
        )

    def test_exact_rename_finds_old_callers_and_new_location(self):
        git(self.root, "mv", "pricing.py", "new price.py")
        result = self.ask(diff="staged")
        self.assertEqual(result.items[0]["action"], "renamed")
        self.assertEqual(result.items[0]["previous"], "pricing.py:1")
        self.assertIn("new price.py:1-2", result.render())
        self.assertIn("HEAD caller checkout.py:4", result.render())

    def test_in_file_removal_preserves_old_edges(self):
        (self.root / "pricing.py").write_text("def replacement():\n    return 2\n")
        result = self.ask(diff="worktree", path="pricing.py")
        changes = [
            (item["action"], item["name"])
            for item in result.items
            if item["group"] == "change"
        ]
        self.assertIn(("deleted", "pricing.discount"), changes)
        self.assertIn(("added", "pricing.replacement"), changes)
        self.assertIn("HEAD caller checkout.py:4", result.render())

    def test_scoped_review_only_reports_skipped_paths_inside_the_anchor(self):
        (self.root / "pricing.py").write_text("def discount(total): return total - 1\n")
        assets = self.root / "assets"
        assets.mkdir()
        (assets / "logo.png").write_bytes(b"\0asset")
        (assets / "binary.py").write_bytes(b"\0source")
        git(self.root, "add", "pricing.py", "assets")
        for view in ("worktree", "staged"):
            with self.subTest(view=view):
                result = self.ask(diff=view, path="pricing.py")
                self.assertEqual(result.status, "ok", result.render())
                self.assertNotIn("outside review", result.render())
                self.assertIn("caller checkout.py:4", result.render())
                self.assertIn("2 binary", self.ask(diff=view, path="assets").render())
                self.assertIn(
                    "1 binary", self.ask(diff=view, path="assets/binary.py").render()
                )
                self.assertIn("2 binary", self.ask(diff=view).render())

    def test_untracked_ignored_and_new_repository(self):
        other = self.base / "new-repo"
        other.mkdir()
        git(other, "init", "-q", "-b", "main")
        (other / "new.py").write_text("def example(): return 1")
        self.assertEqual(self.ask(root=other, diff="worktree").status, "no_match")
        result = self.ask(root=other, diff="worktree", untracked=True)
        self.assertIn("new.example added", result.render())
        self.assertIn("worktree + untracked", result.render())
        git(other, "add", "new.py")
        self.assertIn("new.example added", self.ask(root=other, diff="staged").render())

    def test_cheap_native_fallback_outside_git(self):
        other = self.base / "plain"
        other.mkdir()
        (other / "code.py").write_text("def working(): return 1")
        self.assertEqual(self.ask(root=other, diff="staged").status, "unsupported")
        self.assertIn("working()", self.ask(root=other, symbol="working").render())

    def test_changed_during_review_fails_closed(self):
        file = self.root / "pricing.py"
        file.write_text("def discount(total): return 5")

        def update(event):
            if event.stage == "promote":
                file.write_text("def discount(total): return 6")

        response = self.runtime.context(
            ContextRequest(repository=str(self.root), diff="worktree"),
            progress_callback=update,
        )
        self.assertEqual(response.status, "stale")
        self.assertEqual(response.items, [])

    def test_mixed_structural_and_text_changes_and_cached_views(self):
        (self.root / "notes.md").write_text("# Current support\n")
        (self.root / "math.ts").write_text(
            "export function add(a: number) { return a + 1 }\n"
        )
        git(self.root, "add", "notes.md", "math.ts")
        answer = self.ask(diff="staged")
        self.assertIn("math.add", answer.render())
        self.assertIn("Current support", answer.render())
        self.assertIn("text only", answer.render())
        with patch.object(
            self.runtime.index_service.provider, "extract", side_effect=AssertionError
        ):
            self.assertEqual(answer, self.ask(diff="staged"))
            scoped = self.ask(diff="staged", path="math.ts", include=["changes"])
            self.assertNotIn("notes.md", scoped.render())
            self.assertEqual(len(scoped.items), 1)
        self.assertEqual(self.runtime.get_index_status(self.root).status, "missing")

    def test_bounded_large_review_and_cursor_staleness(self):
        self.assertTrue(next(_hunks(["old"] * 2000, ["new"] * 2000))[-1])
        (self.root / "pricing.py").write_text("def discount(total): return 10")
        for as_json in (False, True):
            page = self.ask(diff="worktree", budget=128, as_json=as_json)
            self.assertIn("pricing.py", page.render(as_json))
            self.assertIsNotNone(page.cursor)
        (self.root / "pricing.py").write_text("def discount(total): return 9")
        stale = self.ask(diff="worktree", budget=128, as_json=True, cursor=page.cursor)
        self.assertEqual(stale.status, "stale")

    def test_same_size_edit_and_corrupt_cache_recover(self):
        initial = self.ask(symbol="pricing.discount")
        self.assertTrue(initial.items)
        path = self.runtime.resolver.resolve(self.root).database_path
        path.write_bytes(b"incomplete cache")
        self.assertEqual(self.runtime.get_index_status(self.root).status, "stale")
        self.assertIn("def discount", self.ask(symbol="pricing.discount").render())

    def test_added_hunk_clips_each_excerpt_to_the_cited_symbol(self):
        (self.root / "new.py").write_text(
            "def first(): return 1\ndef second(): return 2\n"
        )
        git(self.root, "add", "new.py")
        result = self.ask(diff="staged")
        self.assertEqual(
            [e["source"] for e in result.items],
            ["+def first(): return 1", "+def second(): return 2"],
        )

    def test_parse_error_never_certifies_the_disappearance_of_a_symbol(self):
        (self.root / "pricing.py").write_text("def discount(:\n    totally_new = 1\n")
        result = self.ask(diff="worktree")
        self.assertIn("text only", result.render())
        self.assertIn("totally_new", result.render())
        self.assertNotIn("deleted", result.render())

    def test_parser_problem_after_summary_limit_is_not_a_deletion(self):
        for i in range(25):
            (self.root / f"bad{i}.py").write_text("def invalid(:\n")
        git(self.root, "add", "--all")
        git(self.root, "commit", "-qm", "test: include malformed neighbors")
        (self.root / "pricing.py").write_text(
            "def discount(:\n    unusual_identifier = 3\n"
        )
        review = self.ask(diff="worktree", path="pricing.py")
        self.assertIn("text only", review.render())
        self.assertNotIn("deleted", review.render())
        for opts in (
            {"at": "pricing.py:1"},
            {"query": "unusual_identifier"},
            {"symbol": "discount", "path": "pricing.py"},
        ):
            result = self.ask(**opts)
            self.assertIn("parse failed", result.render())
            self.assertNotIn("bad0.py", result.render())
        (self.root / "pricing.py").write_text("def discount(n): return n + 1\n")
        repaired = self.ask(symbol="pricing.discount")
        self.assertNotIn("parse failed", repaired.render())
