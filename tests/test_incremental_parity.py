"""Refresh and full rebuild must agree even when an unchanged caller is rebound."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core.config import Settings
from app.core.context import ContextRequest
from app.core.runtime import build_runtime
from app.indexing.graphify_provider import GraphifyProvider
from app.storage.database import SQLiteIndexStore


def alias(package):
    return json.dumps(
        {"compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": [f"src/{package}/*"]}}}
    )


class IncrementalParityTests(unittest.TestCase):
    def test_unchanged_edit_move_delete_ignore_and_configuration(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            root = base / "example"
            source = root / "src"
            for folder in ("old", "new"):
                (source / folder).mkdir(parents=True)
                (source / folder / "price.ts").write_text(
                    "export function discount(n: number) {return n - 1}\n"
                )
            config = root / "tsconfig.json"
            config.write_text(alias("old"))
            (source / "cart.ts").write_text(
                'import {discount} from "@lib/price"\nexport function checkout(n:number){ return discount(n) }\n'
            )
            live = build_runtime(Settings(allowed_roots=[root], data_dir=base / "live"))

            def compare(step, target):
                with self.subTest(step=step):
                    current = live.index_repository(root)
                    fresh = build_runtime(
                        Settings(allowed_roots=[root], data_dir=base / step)
                    )
                    clean = fresh.index_repository(root)
                    with (
                        SQLiteIndexStore(current.database_path).reader() as updated,
                        SQLiteIndexStore(clean.database_path).reader() as baseline,
                    ):
                        self.assertEqual(
                            updated.audit_digests(), baseline.audit_digests()
                        )
                    request = ContextRequest(symbol="checkout", include=["callees"])
                    result = live.context(request)
                    self.assertEqual(result.render(), fresh.context(request).render())
                    paths = {
                        item["location"].split(":")[0]
                        for item in result.items
                        if item["group"] == "callee"
                    }
                    self.assertEqual(
                        paths, {target} if target else set(), result.render()
                    )

            compare("initial", "src/old/price.ts")
            with patch.object(
                live.index_service.provider, "extract", side_effect=AssertionError
            ):
                self.assertFalse(live.index_repository(root).refreshed)
            config.write_text(alias("new"))
            compare("rebound", "src/new/price.ts")
            new = source / "new" / "price.ts"
            new.write_text("\nexport function discount(n: number) { return n - 3 }\n")
            compare("edit", "src/new/price.ts")
            (root / ".gitignore").write_text("/src/new/\n")
            compare("ignore", None)
            (root / ".gitignore").unlink()
            new.rename(source / "new" / "renamed.ts")
            compare("move", None)
            (source / "new" / "renamed.ts").unlink()
            compare("deletion", None)

    def test_different_grammar_inventory_requires_a_new_generation(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            project = base / "project"
            project.mkdir()
            (project / "main.py").write_text("def hello(): return 42")
            settings = Settings(allowed_roots=[project], data_dir=base / "data")
            original = build_runtime(settings).index_repository(project)
            provider = GraphifyProvider()
            provider.grammars.append(("tree-sitter-test", "1"))
            with patch("app.indexing.service.choose_provider", return_value=provider):
                updated = build_runtime(settings)
                self.assertEqual(updated.get_index_status(project).status, "stale")
                self.assertNotEqual(
                    original.generation, updated.index_repository(project).generation
                )
