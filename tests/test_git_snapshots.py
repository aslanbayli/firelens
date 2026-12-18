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

    def test_globs_escaping_and_folder_anchors_agree_with_local_git(self):
        names = {
            "src/generated.py",
            "src/deep/generated.py",
            "other/src/generated.py",
            "src/private_1.py",
            "src/more/private_1.py",
            "src/shared.py",
            "other/shared.py",
            "!private.py",
            "#private.py",
            "a file.py",
            "a*literal.py",
            "aZliteral.py",
            "pkg/skip.py",
            "pkg/nested/skip.py",
            "pkg/keep.py",
            "pkg/nested/keep.py",
        }
        for name in names:
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("def marker(): pass\n")
        (self.repo / ".gitignore").write_text(
            "src/**/generated.py\nsrc/private_?.py\n/shared.py\n"
            "\\!private.py\n\\#private.py\na\\ file.py\na\\*literal.py\n"
        )
        (self.repo / "pkg/.gitignore").write_text("**/skip.py\n/keep.py\n")
        git(self.repo, "add", "-f", "--all")
        ignored = set(
            git(
                self.repo, "check-ignore", "--no-index", "--", *sorted(names)
            ).splitlines()
        )
        expected = names - ignored
        self.assertIn("other/src/generated.py", expected)
        self.assertNotIn("src/generated.py", expected)
        self.assertEqual(set(scan(self.repo, self.limits).sources) & names, expected)
        for view in ("S", "W", "U"):
            self.assertEqual(set(self.view(view).after.sources) & names, expected)

    def test_unregistered_metadata_cannot_supply_another_repository_history(self):
        other = self.home / "plain"
        other.mkdir()
        marker = other / ".git"
        marker.symlink_to(self.repo / ".git", target_is_directory=True)
        with self.assertRaises(GitUnavailable):
            capture(other, "S", self.limits)
        marker.unlink()
        marker.write_text(f"gitdir: {self.repo / '.git'}\n")
        with self.assertRaises(GitUnavailable):
            capture(other, "W", self.limits)
        linked = self.home / "registered"
        git(self.repo, "worktree", "add", "-q", "-b", "fixture", str(linked))
        marker.write_bytes((linked / ".git").read_bytes())
        with self.assertRaises(GitUnavailable):
            capture(other, "S", self.limits)
        self.assertTrue(capture(linked, "S", self.limits).before.sources)

    def test_submodule_metadata_must_name_its_own_worktree(self):
        root = self.repo / "component"
        metadata = self.repo / ".git/modules/component"
        root.mkdir()
        metadata.parent.mkdir()
        git(root, "init", "-q", "-b", "main", "--separate-git-dir", str(metadata))
        git(root, "config", "core.worktree", os.path.relpath(root, metadata))
        (root / "library.py").write_text("def included(): pass\n")
        git(root, "add", "library.py")
        self.assertIn("library.py", capture(root, "S", self.limits).after.sources)
        git(root, "config", "core.worktree", str(self.repo))
        with self.assertRaises(GitUnavailable):
            capture(root, "S", self.limits)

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
