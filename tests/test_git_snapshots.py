import concurrent.futures
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core.cancellation import OperationCancelledError
from app.indexing.file_io import read_beneath
from app.indexing.git import GitRepository, GitUnavailable
from app.indexing.git_snapshot import capture
from app.indexing.snapshot import Limits, scan
from benchmarks.fixtures.repository import SCENARIOS, create, git, mutate


class GitSnapshotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.repo = create(self.home / "repo", "python")
        self.limits = Limits()

    def view(self, view="W"):
        return capture(self.repo, view, self.limits)

    def test_staged_and_worktree_read_different_bytes(self):
        for step in SCENARIOS["staged"]["steps"]:
            mutate(self.repo, step)
        with patch("app.indexing.git_snapshot.scan", side_effect=AssertionError):
            staged = self.view("S")
        worktree = self.view()
        self.assertIn(b"total - 5", staged.before.sources["pricing.py"])
        self.assertEqual(worktree.before.digest, staged.before.digest)
        self.assertIn(b"total - 4", staged.after.sources["pricing.py"])
        self.assertIn(b"total - 3", worktree.after.sources["pricing.py"])
        self.assertEqual(
            git(self.repo, "show", ":pricing.py").splitlines()[-1],
            "    return total - 4",
        )

    def test_ignored_paths_and_nested_negation(self):
        nested = self.repo / "nested"
        nested.mkdir()
        (nested / ".gitignore").write_text("*.py\n!allowed.py\n")
        for name in ["allowed.py", "skipped.py"]:
            (nested / name).write_text("x = 1")
        (self.repo / ".gitignore").write_text("pricing.py\n")
        git(self.repo, "add", "-f", "nested", ".gitignore")
        for view in ("S", "U", "W"):
            with self.subTest(view=view):
                pair = self.view(view)
                self.assertNotIn("pricing.py", pair.before.sources)
                self.assertNotIn("pricing.py", pair.after.sources)
                self.assertIn("nested/allowed.py", pair.after.sources)
                self.assertNotIn("nested/skipped.py", pair.after.sources)
                self.assertIn("checkout.py", pair.after.sources)
        self.assertEqual(scan(self.repo, self.limits).digest, self.view().after.digest)

    def test_new_branch_staged_and_untracked(self):
        path = self.home / "unborn"
        path.mkdir()
        git(path, "init", "-q", "-b", "main")
        (path / "a b.py").write_text("def staged(): pass")
        (path / "untracked.py").write_text("def untracked(): pass")
        (path / ".gitignore").write_text("ignored.py\n")
        (path / "ignored.py").write_text("x = 2")
        git(path, "add", "--", "a b.py")
        for view in ("S", "W", "U"):
            result = capture(path, view, self.limits)
            self.assertEqual(result.before.sources, {})
            self.assertIn("a b.py", result.after.sources)
            self.assertNotIn("ignored.py", result.after.sources)
            self.assertEqual("untracked.py" in result.after.sources, view == "U")

    def test_worktree_deletion_and_staged_rename_with_spaces(self):
        git(self.repo, "mv", "pricing.py", "new price.py")
        (self.repo / "checkout.py").unlink()
        self.assertEqual(
            self.view().after.changes(self.view().before.manifest),
            (["new price.py"], [], ["checkout.py", "pricing.py"]),
        )
        self.assertIn("checkout.py", self.view("S").after.sources)

    def test_binary_and_symlink_are_never_opened_as_source(self):
        (self.repo / "pricing.py").write_bytes(b"a\0binary")
        outside = self.home / "outside.py"
        outside.write_text("SECRET")
        (self.repo / "external.py").symlink_to(outside)
        git(self.repo, "add", "external.py", "pricing.py")
        for view in ("S", "W", "U"):
            pair = self.view(view)
            self.assertNotIn("pricing.py", pair.after.sources)
            self.assertNotIn("pricing.py", pair.before.sources)
            self.assertNotIn("external.py", pair.after.sources)
            self.assertGreater(pair.skipped, 0)
        (self.repo / "dir").symlink_to(self.home, target_is_directory=True)
        with self.assertRaises(OSError):
            read_beneath(self.repo, Path("dir/outside.py"), byte_limit=100)

    def test_local_helpers_and_parent_process_git_variables_are_disabled(self):
        marker = self.home / "must-not-exist"
        git(self.repo, "config", "core.fsmonitor", f"touch {marker}")
        git(self.repo, "config", "filter.unsafe.clean", f"touch {marker}")
        git(self.repo, "config", "diff.unsafe.textconv", f"touch {marker}")
        (self.repo / ".gitattributes").write_text("*.py filter=unsafe diff=unsafe\n")
        (self.repo / "pricing.py").write_text("def new(): pass")
        with patch.dict(
            os.environ, {"GIT_DIR": "/missing", "GIT_EXTERNAL_DIFF": f"touch {marker}"}
        ):
            self.assertIn("pricing.py", self.view("S").after.sources)
            self.assertIn("pricing.py", self.view().after.sources)
        self.assertFalse(marker.exists())

    def test_parallel_worktrees_do_not_mix_blobs(self):
        other = self.home / "linked"
        git(self.repo, "worktree", "add", "-q", "-b", "other", str(other))
        (other / "pricing.py").write_text("def linked(): pass")
        git(other, "add", "pricing.py")
        with concurrent.futures.ThreadPoolExecutor() as pool:
            one, two = list(
                pool.map(
                    lambda root: capture(root, "S", self.limits), (self.repo, other)
                )
            )
        self.assertEqual(one.before.digest, two.before.digest)
        self.assertNotEqual(one.after.digest, two.after.digest)
        self.assertNotIn(b"linked", one.after.sources["pricing.py"])
        self.assertIn(b"linked", two.after.sources["pricing.py"])

    def test_bounds_cancellation_and_missing_git(self):
        with self.assertRaises(GitUnavailable):
            capture(self.repo, "W", Limits(entries=1))
        with self.assertRaises(GitUnavailable):
            capture(self.repo, "S", Limits(total_bytes=1))
        with self.assertRaises(GitUnavailable):
            GitRepository(self.home)
        with self.assertRaises(OperationCancelledError):
            capture(self.repo, "S", self.limits, lambda: True)
        with self.assertRaises(GitUnavailable):
            GitRepository(self.repo).blobs({b"--help"}, 1, 1)
