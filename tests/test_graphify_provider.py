import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core.cancellation import OperationCancelledError
from app.indexing.graph import PythonProvider
from app.indexing.graph_provider import ProviderError
from app.indexing.graphify_provider import GraphifyProvider, normalize
from app.search.packing import Source
from benchmarks.fixtures.repository import CASES, render


def inputs(name):
    return {
        path: render(value).encode() for path, value in CASES["fixtures"][name].items()
    }


def links(batch):
    nodes = {node.id: node.qualified_name for node in batch.nodes}
    return {
        (nodes[e.source], nodes[e.target], e.line, e.confidence)
        for e in batch.edges
        if e.kind == "calls"
    }


class FixtureProviderTests(unittest.TestCase):
    def setUp(self):
        self.raw = json.loads(Path("benchmarks/fixtures/graphify.json").read_text())
        self.files = inputs("python")

    def test_missing_range_does_not_invent_a_body(self):
        batch = normalize(self.raw, self.files)
        node = next(n for n in batch.nodes if n.qualified_name == "pricing.discount")
        self.assertEqual((node.start, node.end), (1, None))

    def test_locations_and_offsets_must_agree_with_the_original_bytes(self):
        source = "def discount(π):\r\n    return π\r\n".encode()
        self.files["pricing.py"] = source
        span = {
            "name": "discount",
            "scope": [],
            "kind": "function",
            "start": 1,
            "at": 1,
            "end": 2,
            "start_byte": 0,
            "end_byte": len(source) - 2,
            "signature_end": source.index(b"return"),
        }
        half_pi = source.index("π".encode()) + 1
        for invalid in (
            dict(span, end=1),
            dict(span, start_byte=span["signature_end"]),
            dict(span, start_byte=half_pi),
            dict(span, end_byte=len(source) - 3),
        ):
            with self.subTest(invalid=invalid):
                self.raw["facts"] = {"pricing.py": {"spans": [invalid]}}
                batch = normalize(self.raw, self.files)
                node = next(
                    n for n in batch.nodes if n.qualified_name == "pricing.discount"
                )
                self.assertIsNone(node.end)
        self.raw["facts"] = {
            "pricing.py": {"spans": [dict(span, signature_end=half_pi)]}
        }
        batch = normalize(self.raw, self.files)
        node = next(n for n in batch.nodes if n.qualified_name == "pricing.discount")
        self.assertIsNone(Source(source).signature(node))
        self.assertEqual(node.end, 2)

    def test_bad_range_suffix_and_duplicate_id_cannot_relabel_other_nodes(self):
        original = next(n for n in self.raw["nodes"] if n["id"] == "pricing_discount")
        self.raw["nodes"].append(
            dict(original, source_file="display.py", label="other()")
        )
        self.raw["nodes"].extend(
            dict(original, id="invalid", source_location=location)
            for location in ("L2-L1", "L1-L300", "L1-0")
        )
        batch = normalize(self.raw, self.files)
        self.assertEqual(
            [
                node.qualified_name
                for node in batch.nodes
                if node.provider_id == "pricing_discount"
            ],
            ["pricing.discount", "display.other"],
        )
        self.assertFalse(any(n.provider_id == "invalid" for n in batch.nodes))

    def test_legacy_direction_applies_to_method_ownership(self):
        self.raw["nodes"].append(
            {
                "source_file": "pricing.py",
                "id": "class",
                "label": "Price",
                "source_location": "L1",
                "file_type": "code",
            }
        )
        self.raw["edges"].append(
            {
                "source_file": "pricing.py",
                "source": "pricing_discount",
                "target": "class",
                "_src": "class",
                "_tgt": "pricing_discount",
                "relation": "method",
                "confidence": "EXTRACTED",
                "source_location": "L1",
            }
        )
        batch = normalize(self.raw, self.files)
        self.assertIn("pricing.Price.discount", [n.qualified_name for n in batch.nodes])

    def test_parallel_sites_and_legacy_direction(self):
        edge = next(e for e in self.raw["edges"] if e["relation"] == "calls")
        edge["_src"], edge["_tgt"] = edge["source"], edge["target"]
        edge["source"], edge["target"] = edge["target"], edge["source"]
        self.raw["nodes"].reverse()
        self.raw["edges"].append(dict(edge, relation="references"))
        batch = normalize(self.raw, self.files)
        self.assertIn(
            ("checkout.checkout", "pricing.discount", 4, "explicit"), links(batch)
        )
        self.assertTrue(any(e.kind == "references" for e in batch.edges))

    def test_bad_nodes_and_foreign_endpoints_are_not_followed(self):
        good = self.raw["nodes"][0]
        bad = [
            None,
            {},
            dict(good, id=[]),
            dict(good, label="x\nbad"),
            dict(good, source_file="../other.py"),
            dict(good, source_location="L999"),
        ]
        self.raw["nodes"].extend(bad)
        self.raw["edges"].extend([None, {}, {"source": [], "target": "x"}])
        batch = normalize(self.raw, self.files)
        self.assertTrue(batch.diagnostics)
        self.assertEqual(len(batch.nodes), 8)
        self.assertEqual(len(links(batch)), 2)
        self.assertTrue(all(node.path in self.files for node in batch.nodes))
        with self.assertRaises(ProviderError):
            normalize({"edges": {}}, self.files)

    def test_missing_or_ambiguous_endpoints_do_not_become_confirmed(self):
        duplicate = next(n for n in self.raw["nodes"] if n["id"] == "pricing_discount")
        self.raw["nodes"].append(duplicate)
        batch = normalize(self.raw, self.files)
        self.assertEqual(len({n.id for n in batch.nodes}), len(batch.nodes))
        self.assertFalse(
            any(dst == "pricing.discount" for _, dst, _, _ in links(batch))
        )
        self.assertTrue(any(f.reason == "ambiguous" for f in batch.unresolved))
        del self.files["pricing.py"]
        batch = normalize(self.raw, self.files)
        self.assertFalse(any(n.path == "pricing.py" for n in batch.nodes))

    def test_reject_illegal_staging_paths(self):
        for path in [
            "../escape.py",
            "/escape.py",
            "C:\\bad.py",
            "a/../b.py",
            ".git/secret.py",
        ]:
            with self.subTest(path=path), self.assertRaises(ProviderError):
                GraphifyProvider().extract({path: b"pass"})


class LiveGraphifyTests(unittest.TestCase):
    def test_signature_preserves_indentation_and_stops_before_inline_body(self):
        source = (
            "# café\r\nclass Service:\r\n"
            "    @staticmethod\r\n"
            "    def hint(π: str = '):') -> str: return π\r\n"
        ).encode()
        for provider in (GraphifyProvider(), PythonProvider()):
            with self.subTest(provider=provider.name):
                batch = provider.extract({"demo.py": source})
                nodes = {node.qualified_name: node for node in batch.nodes}
                signature = Source(source).signature(nodes["demo.Service.hint"])
                self.assertEqual((signature.first, signature.last), (3, 4))
                self.assertEqual(
                    signature.text,
                    "    @staticmethod\n    def hint(π: str = '):') -> str:",
                )
                self.assertEqual(
                    Source(source).signature(nodes["demo.Service"]).text,
                    "class Service:",
                )
        invalid = PythonProvider().extract({"demo.py": b"def hint(): return '\xff'"})
        self.assertFalse(invalid.nodes)
        self.assertIn("demo.py", invalid.file_issues)

    def test_python_and_typescript_calls(self):
        python = GraphifyProvider().extract(inputs("python"))
        self.assertEqual(
            links(python),
            {
                ("checkout.checkout", "pricing.discount", 4, "explicit"),
                ("tests.test_checkout.test_total", "checkout.checkout", 5, "explicit"),
            },
        )
        self.assertEqual(
            [n.location for n in python.nodes if n.is_test],
            ["tests/test_checkout.py:4-5"],
        )
        ts = GraphifyProvider().extract(inputs("typescript"))
        self.assertEqual(
            links(ts), {("src.cart.checkout", "src.price.discount", 3, "explicit")}
        )
        price = next(n for n in ts.nodes if n.qualified_name == "src.price.discount")
        self.assertEqual((price.start, price.end), (1, 3))

    def test_receiver_and_unknown_dispatch(self):
        batch = GraphifyProvider().extract(inputs("receiver"))
        self.assertIn(
            (
                "runtime.Runtime.run",
                "services.IndexService.index_repository",
                8,
                "inferred",
            ),
            links(batch),
        )
        self.assertFalse(
            any(
                "Other" in target or "dynamic" in source
                for source, target, _, _ in links(batch)
            )
        )
        self.assertIn(
            (11, "service.index_repository"),
            {(f.line, f.reference) for f in batch.unresolved},
        )
        self.assertEqual(
            {
                n.qualified_name: n.end
                for n in batch.nodes
                if n.name == "index_repository"
            },
            {
                "services.IndexService.index_repository": 3,
                "services.Other.index_repository": 7,
            },
        )

    def test_python_local_bindings_override_imports_and_preserve_other_calls(self):
        batch = GraphifyProvider().extract(
            {
                "tax.py": b"def fee(): return 1\n",
                "other.py": b"def fee(): return 2\n",
                "checkout.py": (
                    b"from tax import fee\n"
                    b"def total(): return fee()\n"
                    b"def shadow(fee): return fee()\n"
                    b"def replace():\n    fee = lambda: 3\n    return fee()\n"
                    b"def inner():\n    from other import fee\n    return fee()\n"
                    b"def mixed(client): return client.unknown(fee())\n"
                ),
            }
        )
        self.assertEqual(
            links(batch),
            {
                ("checkout.total", "tax.fee", 2, "explicit"),
                ("checkout.inner", "other.fee", 9, "explicit"),
                ("checkout.mixed", "tax.fee", 10, "explicit"),
            },
        )
        missing = {(f.line, f.reference) for f in batch.unresolved if f.kind == "calls"}
        self.assertEqual(missing, {(3, "fee"), (6, "fee"), (10, "client.unknown")})

    def test_shadowed_default_exports_and_commonjs_bindings(self):
        batch = GraphifyProvider().extract(
            {
                "price.ts": b"export default function net(n: number) { return n - 1 }\n",
                "buy.ts": (
                    b"import discount from './price'\n"
                    b"function cart() { return discount(5) }\n"
                    b"function dynamic(discount: any) { return discount(5) }\n"
                ),
                "items.cjs": (
                    b"exports.charge = function charge(amount) {\n return 99\n}\n"
                    b"module.exports.levy = n => n + 2;\n"
                ),
                "client.cjs": (
                    b"const { charge, levy } = require('./items')\n"
                    b"function cart() { return charge(1) }\n"
                    b"function dynamic(charge) { return charge(levy(1)) }\n"
                ),
            }
        )
        self.assertEqual(
            links(batch),
            {
                ("buy.cart", "price.net", 2, "explicit"),
                ("client.cart", "items.charge", 2, "explicit"),
                ("client.dynamic", "items.levy", 3, "explicit"),
            },
        )
        exports = {
            n.name: (n.start, n.end)
            for n in batch.nodes
            if n.kind != "file" and n.path == "items.cjs"
        }
        self.assertEqual(exports, {"charge": (1, 3), "levy": (4, 4)})
        self.assertTrue(
            {"discount", "charge"} <= {f.reference for f in batch.unresolved}
        )

    def test_real_wrapper_has_a_typed_call_site(self):
        files = {
            name: Path(name).read_bytes()
            for name in ["app/core/runtime.py", "app/indexing/service.py"]
        }
        batch = GraphifyProvider().extract(files)
        line = next(
            i
            for i, text in enumerate(files["app/core/runtime.py"].splitlines(), 1)
            if b"self.index_service.index_repository(" in text
        )
        self.assertIn(
            (
                "app.core.runtime.FireLensRuntime.index_repository",
                "app.indexing.service.IndexService.index_repository",
                line,
                "inferred",
            ),
            links(batch),
        )

    def test_decorated_async_nested_ranges_and_unicode(self):
        source = "@decorate\r\nasync def outer():\r\n    def inner():\r\n        return 'é'\r\n    return inner()\r\n"
        batch = GraphifyProvider().extract({"demo.py": source.encode()})
        nodes = {n.qualified_name: n for n in batch.nodes}
        self.assertEqual(nodes["demo.outer"].location, "demo.py:1-5")
        self.assertEqual(nodes["demo.outer.inner"].location, "demo.py:3-4")

    def test_deleted_source_and_alias_changes(self):
        files = inputs("typescript")
        provider = GraphifyProvider()
        first = provider.extract(files)
        self.assertTrue(links(first))
        del files["src/price.ts"]
        updated = provider.extract(files)
        self.assertFalse(
            any("discount" in target for _, target, _, _ in links(updated))
        )

    def test_worker_is_cancelled_and_private_cache_removed(self):
        calls = 0

        def cancel():
            nonlocal calls
            calls += 1
            return calls > 6

        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(tempfile, "tempdir", temp),
        ):
            with self.assertRaises(OperationCancelledError):
                GraphifyProvider().extract(inputs("python"), cancel)
            self.assertEqual(os.listdir(temp), [])
            with self.assertRaisesRegex(ProviderError, "timed out"):
                GraphifyProvider(timeout=0).extract(inputs("python"))
            self.assertEqual(os.listdir(temp), [])
            GraphifyProvider().extract(inputs("python"))
            self.assertEqual(os.listdir(temp), [])
