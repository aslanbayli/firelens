import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from app.core.config import Settings
from app.core.runtime import build_runtime
from app.interfaces.cli import run
from app.storage.database import SQLiteIndexStore
from benchmarks.fixtures.repository import create


class IndexManagementTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = create(self.base / "project", "python")
        self.settings = Settings(
            data_dir=self.base / "data", allowed_roots=[self.base]
        )
        self.runtime = build_runtime(self.settings)
        self.runtime.index_repository(self.root)
        self.db = self.runtime.resolver.resolve(self.root).database_path
        self.view = self.db.parent / "views" / "H" / "firelens.db"
        self.view.parent.mkdir(parents=True)
        shutil.copy(self.db, self.view)

    def cli(self, *args, code=0):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            result = run(list(args), runtime=self.runtime)
        self.assertEqual(result, code, errors.getvalue())
        if not code:
            return json.loads(output.getvalue())

    def test_remove_preserves_source_and_unrelated_files(self):
        extra = self.db.parent / "extra"
        extra.touch()
        entry, = self.cli("list", "--all")
        self.assertEqual(entry["size_bytes"], self.db.stat().st_size * 2)
        self.assertEqual(entry["status"], "available")
        self.assertEqual(self.cli("prune", "--apply"), [])
        with SQLiteIndexStore(self.view).reader():
            self.cli("remove", str(self.root), code=2)
            self.assertTrue(self.db.exists())
        self.assertTrue(self.cli("remove", str(self.root))["removed"])
        self.assertFalse(self.db.exists())
        self.assertFalse(self.view.exists())
        self.assertTrue(extra.exists())
        self.assertTrue((self.root / "pricing.py").exists())
        self.cli("remove", str(self.root), code=2)

    def test_prune_view_only_project(self):
        self.db.unlink()
        shutil.rmtree(self.root)
        self.assertEqual(self.cli("list"), [])
        entry, = self.cli("list", "--all")
        self.assertEqual(entry["status"], "missing")
        self.assertEqual(self.cli("prune"), [entry])
        self.assertEqual(self.cli("prune", "--dry-run"), [entry])
        self.assertTrue(self.view.exists())
        removed, = self.cli("prune", "--apply")
        self.assertTrue(removed["removed"])
        self.assertFalse(self.view.exists())
        self.assertEqual(self.cli("list", "--all"), [])

    def test_allowlist_applies_to_deleted_projects(self):
        shutil.rmtree(self.root)
        self.runtime = build_runtime(
            self.settings.model_copy(
                update={"allowed_roots": [self.base / "other"]}
            )
        )
        self.assertEqual(self.cli("list", "--all"), [])
        self.assertEqual(self.cli("prune", "--apply"), [])
        self.cli("remove", str(self.root), code=2)
        self.assertTrue(self.db.exists())

    def test_refuse_symlinked_view(self):
        shutil.rmtree(self.root)
        self.view.unlink()
        self.view.symlink_to(self.db)
        self.assertEqual(self.cli("prune", "--apply"), [])
        self.cli("remove", str(self.root), code=2)
        self.assertTrue(self.db.exists())

    def test_prune_rechecks_missing_project(self):
        shutil.rmtree(self.root)
        preview = self.cli("prune")
        self.assertEqual(len(preview), 1)
        self.root.mkdir()
        with patch.object(self.runtime.catalog, "list_indexes", return_value=preview):
            self.assertEqual(self.cli("prune", "--apply"), [])
        self.assertTrue(self.db.exists())

    def test_permission_error_is_not_a_missing_project(self):
        original = Path.stat

        def restricted_stat(path, *args, **kwargs):
            if path == self.root:
                raise PermissionError("inaccessible project")
            return original(path, *args, **kwargs)

        with patch.object(Path, "stat", restricted_stat):
            self.assertEqual(self.cli("prune", "--apply"), [])
        self.assertTrue(self.db.exists())

    def test_remove_deleted_project_by_original_path(self):
        shutil.rmtree(self.root)
        self.assertTrue(self.cli("remove", str(self.root))["removed"])
        self.assertFalse(self.db.exists())
        self.assertFalse(self.view.exists())
