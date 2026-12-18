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
