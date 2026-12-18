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
    def test_reuse_keeps_python_ranges_and_resolves_calls_against_current_exports(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            root = base / "example"
            root.mkdir()
            source = root / "prices.py"
            source.write_text("def fee(n): return n - 1\n")
            (root / "cart.py").write_bytes(
                b"from prices import fee as charge\r\n\r\ndef total(n):\r\n    return charge(n)\r\n"
            )
            (root / "test_cart.py").write_text(
                "from cart import total\n\ndef test_empty(): assert total(1) == 0\n"
            )
            config = root / "tsconfig.json"
            config.write_text(alias("old"))
            live = build_runtime(Settings(allowed_roots=[root], data_dir=base / "live"))
            self.assertEqual(live.index_repository(root).reused_ast_count, 0)

            def compare(step, hits):
                with self.subTest(step=step):
                    current = live.index_repository(root)
                    self.assertTrue(current.refreshed)
                    self.assertEqual(current.reused_ast_count, hits)
                    fresh = build_runtime(
                        Settings(allowed_roots=[root], data_dir=base / step)
                    )
                    clean = fresh.index_repository(root)
                    self.assertEqual(clean.reused_ast_count, 0)
                    with (
                        SQLiteIndexStore(current.database_path).reader() as updated,
                        SQLiteIndexStore(clean.database_path).reader() as baseline,
                    ):
                        self.assertEqual(
                            updated.audit_digests(), baseline.audit_digests()
                        )
                    request = ContextRequest(
                        symbol="cart.total", include=["definition", "callees", "tests"]
                    )
                    result = live.context(request)
                    self.assertEqual(result.render(), fresh.context(request).render())
                    return result.render()

            source.write_text("def fee(n, tax=0): return n - 1 + tax\n")
            self.assertIn("callee prices.py:1", compare("signature", 2))
            source.write_text("def replacement(n): return n\n")
            self.assertNotIn("callee prices.py", compare("renamed", 2))
            source.write_text("def fee(:\n")
            self.assertNotIn("callee prices.py", compare("broken", 2))
            source.write_text("\ndef fee(n): return n - 2\n")
            self.assertIn("callee prices.py:2", compare("restored", 2))
            config.write_text(alias("new"))
            compare("configuration", 0)
            (root / ".gitignore").write_text("test_cart.py\n")
            self.assertNotIn("test_empty", compare("ignore", 0))
            source.unlink()
            self.assertNotIn("callee prices.py", compare("deletion", 0))

    def test_worker_checks_ast_key_namespace_and_payload_before_reuse(self):
        provider = GraphifyProvider()
        sources = {f"f{i}.py": f"def old{i}(): return {i}\n".encode() for i in range(6)}
        fragments = provider.extract(sources, fragments={}).fragments
        self.assertEqual(set(fragments), set(sources))
        sources["f0.py"] = b"def current(): return 42\n"
        for path, index, bad in [
            ("f1.py", 1, "v-other"),
            ("f2.py", 2, "../outside"),
            ("f3.py", 3, "invalid JSON"),
        ]:
            row = json.loads(fragments[path])
            row[index] = bad
            fragments[path] = json.dumps(row).encode() + b"\n"
        fragments["f4.py"] = b"incomplete\n"
        updated = provider.extract(sources, fragments=fragments)
        self.assertEqual(updated.cache_hits, 1)
        self.assertEqual(updated.nodes, provider.extract(sources).nodes)
        self.assertEqual(set(updated.fragments), set(sources))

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
