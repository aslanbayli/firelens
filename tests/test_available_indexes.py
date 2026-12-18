import tempfile
import unittest
from pathlib import Path

from app.core.config import Settings
from app.core.runtime import FireLensRuntime


class AvailableIndexTests(unittest.TestCase):
    def test_discovery_returns_latest_generation_only_in_allowed_scope(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            first, second, data = root / "first", root / "second", root / "data"
            first.mkdir()
            second.mkdir()
            all_roots = FireLensRuntime(
                Settings(data_dir=data, allowed_roots=[root], graph_provider="python")
            )
            all_roots.index_repository(first)
            all_roots.index_repository(second)
            (first / "example.py").write_text("def task(): pass\n")
            latest = all_roots.index_repository(first)
            limited = FireLensRuntime(
                Settings(data_dir=data, allowed_roots=[first], graph_provider="python")
            )
            (result,) = limited.list_available_indexes()
            self.assertEqual(result.repository_path, str(first))
            self.assertEqual(result.generation, latest.generation)
            self.assertEqual(result.status, "ready")
            (first / "example.py").write_text("def edited(): pass\n")
            self.assertEqual(limited.index_service.indexed_roots(), [first])
            (stale,) = limited.list_available_indexes()
            self.assertEqual(stale.status, "stale")
            self.assertEqual(stale.changed_paths, ["example.py"])
            self.assertEqual(stale.generation, latest.generation)

    def test_never_write_cache_inside_source_or_inspect_cache_as_a_project(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            repo = base / "project"
            repo.mkdir()
            linked = base / "linked"
            linked.symlink_to(repo, target_is_directory=True)
            for data in (repo, repo / ".indexes", linked / "cache"):
                runtime = FireLensRuntime(
                    Settings(
                        data_dir=data, allowed_roots=[base], graph_provider="python"
                    )
                )
                with self.assertRaisesRegex(ValueError, "FIRELENS_DATA_DIR"):
                    runtime.index_repository(repo)
            self.assertEqual(list(repo.iterdir()), [])
            indexes = base / "private"
            child = indexes / "v5"
            child.mkdir(parents=True)
            runtime = FireLensRuntime(
                Settings(
                    data_dir=indexes, allowed_roots=[base], graph_provider="python"
                )
            )
            with self.assertRaisesRegex(ValueError, "FIRELENS_DATA_DIR"):
                runtime.index_repository(child)
