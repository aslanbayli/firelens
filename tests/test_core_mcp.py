import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core.config import Settings, default_data_directory
from app.core.models import SearchRequest
from app.core.repositories import RepositoryResolver


class SettingsTests(unittest.TestCase):
    def test_allowed_roots_use_the_platform_path_separator(self):
        with patch.dict(
            os.environ, {"FIRELENS_ALLOWED_ROOTS": os.pathsep.join(["/one", "/two"])}
        ):
            self.assertEqual(Settings().allowed_roots, [Path("/one"), Path("/two")])

    def test_process_config_uses_no_repository_dotenv(self):
        with self.assertRaises(ValueError):
            Settings(_env_file="repository-settings.txt")
        self.assertEqual(Settings(_env_file=None), Settings())
        self.assertFalse(default_data_directory().is_relative_to(Path.cwd()))

    def test_settings_validate_environment_after_applying_explicit_overrides(self):
        values = {
            "firelens_graph_timeout": "72",
            "FIRELENS_REUSE": "true",
            "FIRELENS_MAX_WALK_ENTRIES": "invalid",
            "FIRELENS_DATA_DIR": "./private-data",
            "FIRELENS_UNKNOWN_KEY": "ignored",
        }
        with patch.dict(os.environ, values):
            with self.assertRaises(ValueError):
                Settings()
            settings = Settings(max_walk_entries=42, reuse=False)
            self.assertEqual(settings.max_walk_entries, 42)
            self.assertFalse(settings.reuse)
            self.assertTrue(Settings(max_walk_entries=42).reuse)
            self.assertEqual(settings.graph_timeout, 72)
            self.assertEqual(settings.data_dir, (Path.cwd() / "private-data").resolve())

    def test_retired_environment_keys_warn_without_values(self):
        retired = [
            "FIRELENS_EMBEDDING_MODEL",
            "FIRELENS_BM25_PATH_WEIGHT",
            "FIRELENS_LEXICAL_FUZZY_BONUS",
            "FIRELENS_GRAPH_MAX_HOPS",
            "FIRELENS_GRAPH_TESTS_WEIGHT",
            "FIRELENS_MAX_CHUNKS_PER_FILE",
            "FIRELENS_RETRIEVAL_CONFIG_NAME",
            "firelens_default_max_snippet_chars",
            "FIRELENS_MAX_LEXICAL_DOCUMENTS_RANKED",
        ]
        current = {"FIRELENS_GRAPH_PROVIDER": "python", "FIRELENS_GRAPH_TIMEOUT": "60"}
        with (
            patch.dict(os.environ, dict.fromkeys(retired, "private-value") | current),
            self.assertWarns(UserWarning) as result,
        ):
            Settings()
        for key in retired:
            self.assertIn(key, str(result.warning))
        for key in current:
            self.assertNotIn(key, str(result.warning))
        self.assertNotIn("private-value", str(result.warning))

    def test_invalid_requests_and_settings(self):
        for changes in [
            {"query": " "},
            {"query": "a", "top_k": 21},
            {"query": "a", "max_snippet_chars": 32001},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                SearchRequest(**changes)
        for changes in [
            {"allowed_roots": []},
            {"max_fuzzy_candidates": 513},
            {"max_total_snippet_chars": 64001},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                Settings(**changes)


class RepositoryResolverTests(unittest.TestCase):
    def test_resolver_canonicalizes_and_derives_stable_database_path(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            allowed_root = root / "allowed"
            repository = allowed_root / "project"
            data_dir = root / "indexes"
            repository.mkdir(parents=True)
            resolver = _resolver(data_dir, [allowed_root])

            first = resolver.resolve(repository / ".")
            second = resolver.resolve(str(repository))

        self.assertEqual(first.root, repository.resolve())
        self.assertEqual(first.database_path, second.database_path)
        self.assertEqual(first.database_path.parent.parent, data_dir.resolve() / "v5")
        self.assertEqual(first.database_path.name, "firelens.db")

    def test_resolver_rejects_missing_files_and_outside_directories(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            allowed_root = root / "allowed"
            outside_root = root / "outside"
            allowed_root.mkdir()
            outside_root.mkdir()
            file_path = allowed_root / "file.py"
            file_path.write_text("pass\n", encoding="utf-8")
            resolver = _resolver(root / "indexes", [allowed_root])

            invalid_paths = [root / "missing", file_path, outside_root]
            for invalid_path in invalid_paths:
                with self.subTest(path=invalid_path), self.assertRaises(ValueError):
                    resolver.resolve(invalid_path)

    def test_resolver_rejects_symlink_escape(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            allowed_root = root / "allowed"
            outside_repository = root / "outside"
            allowed_root.mkdir()
            outside_repository.mkdir()
            symlink = allowed_root / "linked-repository"
            symlink.symlink_to(outside_repository, target_is_directory=True)
            resolver = _resolver(root / "indexes", [allowed_root])

            with self.assertRaises(ValueError):
                resolver.resolve(symlink)

    def test_path_filters_are_relative_portable_prefixes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            resolver = _resolver(root / "indexes", [root])

            self.assertIsNone(resolver.validate_path_filter(None))
            self.assertIsNone(resolver.validate_path_filter("  "))
            self.assertIsNone(resolver.validate_path_filter("."))
            self.assertEqual(
                resolver.validate_path_filter("./app\\core/"),
                "app/core",
            )

            invalid_filters = [
                "/absolute/path.py",
                "C:\\absolute\\path.py",
                "C:drive-relative.py",
                "\\rooted\\path.py",
                "../outside.py",
                "app/../outside.py",
                "bad\x00path.py",
            ]
            for path_filter in invalid_filters:
                with (
                    self.subTest(path_filter=path_filter),
                    self.assertRaises(ValueError),
                ):
                    resolver.validate_path_filter(path_filter)


def _resolver(data_dir: Path, allowed_roots: list[Path]) -> RepositoryResolver:
    configured = Settings(
        _env_file=None,
        data_dir=data_dir,
        allowed_roots=allowed_roots,
    )
    return RepositoryResolver(configured)


if __name__ == "__main__":
    unittest.main()
