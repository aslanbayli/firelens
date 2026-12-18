"""Matrix checks run against the installed pinned wheel, with and without extras."""

import importlib.util
import unittest

from app.indexing.graphify_provider import GraphifyProvider
from benchmarks.fixtures.languages import EXAMPLES

OPTIONAL_GRAMMARS = {
    "terraform": "tree_sitter_hcl",
    "ocaml": "tree_sitter_ocaml",
    "vbnet": "tree_sitter_vb_dotnet",
    "pascal": "tree_sitter_pascal",
    "solidity": "tree_sitter_solidity",
    "r": "tree_sitter_language_pack",
    "erlang": "tree_sitter_language_pack",
}


def available(case):
    grammar = OPTIONAL_GRAMMARS.get(case.format)
    return grammar is None or importlib.util.find_spec(grammar) is not None


def sources(**options):
    return {p: text for case in EXAMPLES for p, text in case.files(**options).items()}


class GraphifyLanguageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.provider = GraphifyProvider()
        cls.sources = sources()
        cls.batch = cls.provider.extract(cls.sources)
        cls.nodes = {item.id: item for item in cls.batch.nodes}

    def test_java_annotated_tests_exclude_disabled_and_ignored_methods(self):
        batch = self.provider.extract(
            {
                "src/test/java/CartTest.java": b"""class CartTest {
    @org.junit.jupiter.api.Test
    @DisplayName("sale")
    void addsDiscount() { checkout(); }
    @ParameterizedTest void comparesTotals() {}
    @Disabled("slow") @Test void testLater() {}
    @Test @Ignore void testIgnored() {}
    // @Test
    void helper() {}
    @Disabled class Archived {
        @Test void oldBehavior() {}
    }
}
"""
            }
        )
        methods = {n.name: n for n in batch.nodes}
        self.assertIn("testLater", methods)
        self.assertIn("oldBehavior", methods)
        self.assertEqual(
            {name for name, node in methods.items() if node.is_test},
            {"addsDiscount", "comparesTotals"},
        )
        self.assertEqual(methods["addsDiscount"].start, 2)

    def test_rust_inline_tests_keep_their_attributes_and_exclude_ignored_cases(self):
        src = b"""#[cfg(test)]
mod tests {
    #[test]
    fn empty_cart() { checkout(); }
    #[tokio::test]
    async fn after_login() {}
    // #[test]
    fn helper() {}
}
"""
        batch = self.provider.extract(
            {
                "src/cart.rs": src,
                "tests/checkout.rs": b'#[test]\n#[ignore = "manual"]\n// note\nfn test_pending() {}\n',
            }
        )
        methods = {n.name: n for n in batch.nodes}
        self.assertIn("test_pending", methods)
        self.assertEqual(
            {name for name, node in methods.items() if node.is_test},
            {"empty_cart", "after_login"},
        )
        case = methods["empty_cart"]
        self.assertEqual((case.start, case.end), (3, 4))
        self.assertEqual(
            src[case.start_byte : case.end_byte],
            b"#[test]\n    fn empty_cart() { checkout(); }",
        )

    def test_web_test_callbacks_require_a_named_import_and_an_unshadowed_call(self):
        src = b"""import { it, expect, xit } from '@jest/globals'
import { fee } from './cart'
describe('cart', () => {
  it('empty', () => {
    expect(fee(0)).toEqual(0)
  })
  xit('shipping', () => { fee(1) })
  it('shadow', (fee) => { fee(2) })
  it('not imported', () => { price(3) })
})
describe.skip('manual', () => {
  it('remote', () => { fee(4) })
})
"""
        batch = self.provider.extract(
            {
                "cart.test.ts": src,
                "cart.ts": b"export function fee(n: number) { return n }\n",
                "other.ts": b"export function price(n: number) { return n }\n",
            }
        )
        nodes = {n.id: n for n in batch.nodes}
        self.assertEqual(
            sorted(n.name for n in nodes.values() if n.is_test),
            ["it('empty')", "it('not imported')", "it('shadow')"],
        )
        calls = sorted(
            (e.line, nodes[e.source].name, nodes[e.target].name, e.confidence)
            for e in batch.edges
            if e.kind == "calls" and nodes[e.source].kind != "file"
        )
        self.assertEqual(
            calls,
            [
                (5, "it('empty')", "fee", "inferred"),
                (7, "xit('shipping')", "fee", "inferred"),
                (12, "it('remote')", "fee", "inferred"),
            ],
        )
        case = next(n for n in nodes.values() if n.name == "it('empty')")
        self.assertEqual((case.start, case.end), (4, 6))
        self.assertEqual(
            src[case.start_byte : case.signature_end], b"it('empty', () => "
        )

    def test_web_callback_aliases_skip_type_only_imports_and_unrelated_runners(self):
        batch = self.provider.extract(
            {
                "cart.js": b"export function fee(n) { return n }\n",
                "dup.js": b"export function fee(n) { return -n }\n",
                "cart.spec.js": b"""import { fee as total } from './cart.js'
test('simple', function () { total(1) })
test.skip('later', () => { total(2) })
test('simple', () => { total(3) })
""",
                "typed.test.ts": b"import type { fee } from './cart.js'\nit('type', () => { fee() })\n",
                "mixed.test.ts": b"import { type fee } from './cart.js'\nit('type', () => { fee() })\n",
                "helper.test.js": b"function run(test) { test('fake', () => {}) }\n",
                "custom.test.ts": b"import { it } from './custom'\nit('not a test', () => {})\n",
                "app.js": b"test('unrelated', () => {})\n",
            }
        )
        nodes = {n.id: n for n in batch.nodes}
        self.assertEqual(
            sorted(n.path for n in nodes.values() if n.is_test),
            ["cart.spec.js", "cart.spec.js", "mixed.test.ts", "typed.test.ts"],
        )
        self.assertEqual(
            sorted(
                (nodes[e.source].path, e.line, nodes[e.target].path)
                for e in batch.edges
                if e.kind == "calls" and nodes[e.source].kind != "file"
            ),
            [("cart.spec.js", line, "cart.js") for line in [2, 3, 4]],
        )

    def test_multifile_declarations_and_original_crlf_byte_offsets(self):
        self.assertEqual(len(EXAMPLES), 40)
        for case in EXAMPLES:
            with self.subTest(format=case.format):
                body = self.sources[case.target]
                self.assertIn("π".encode(), body)
                self.assertIn(b"\r\n", body)
                if not available(case):
                    self.assertIn(case.target + ":", "\n".join(self.batch.diagnostics))
                    continue
                hits = [
                    n
                    for n in self.batch.nodes
                    if n.path == case.target
                    and n.name == case.name
                    and n.start == case.first
                ]
                self.assertEqual(len(hits), 1, hits)
                node = hits[0]
                self.assertEqual(node.end, case.last)
                self.assertIsNotNone(node.start_byte)
                self.assertIsNotNone(node.end_byte)
                self.assertEqual(body[: node.start_byte].count(b"\n") + 1, case.first)
                self.assertEqual(
                    body[: node.end_byte].rstrip(b"\r\n").count(b"\n") + 1, case.last
                )
                self.assertIn(case.name.encode(), body[node.start_byte : node.end_byte])

    def test_malformed_bytes_never_serve_old_structural_facts(self):
        malformed = self.provider.extract(sources(malformed=True))
        invalid = {case.target for case in EXAMPLES}
        self.assertFalse(invalid.intersection(n.path for n in malformed.nodes))
        notes = "\n".join(malformed.diagnostics)
        for path in sorted(invalid):
            self.assertIn(path + ":", notes)

    def test_syntax_errors_in_valid_utf8_drop_structural_facts(self):
        files = dict(self.sources)
        for case in EXAMPLES:
            files[case.target] = case.broken_source()
        broken = self.provider.extract(files)
        indexed = {node.path for node in broken.nodes}
        for case in EXAMPLES:
            if available(case):
                with self.subTest(format=case.format):
                    self.assertNotIn(case.target, indexed)
                    self.assertIn(
                        "lexical evidence only", broken.file_issues.get(case.target, "")
                    )

    def test_dart_calls_are_not_declarations(self):
        self.assertNotIn(
            ("dart/price_test.dart", "dartFee"),
            [(n.path, n.name) for n in self.batch.nodes],
        )

    def test_unrelated_language_subprojects_are_disjoint(self):
        for edge in self.batch.edges:
            self.assertEqual(
                self.nodes[edge.source].path.split("/")[0],
                self.nodes[edge.target].path.split("/")[0],
                edge,
            )

    def test_calls_references_and_component_imports(self):
        for case in EXAMPLES:
            if not available(case) or case.wave == "D":
                continue
            with self.subTest(format=case.format):
                expected = "calls"
                if case.format in {"sql", "html"}:
                    expected = "references"
                if case.format in {"vue", "svelte", "astro", "css"}:
                    expected = "imports"
                links = [
                    edge
                    for edge in self.batch.edges
                    if self.nodes[edge.source].path == case.test
                    and self.nodes[edge.target].path == case.target
                    and edge.kind == expected
                ]
                if expected != "imports":
                    links = [
                        edge
                        for edge in links
                        if self.nodes[edge.target].name == case.name
                        and edge.line == case.line
                    ]
                self.assertTrue(links)
                if expected == "calls":
                    self.assertTrue(
                        all(self.nodes[edge.source].is_test for edge in links)
                    )
                for edge in links:
                    if edge.original_kind == "syntax_calls":
                        self.assertEqual(edge.confidence, "inferred")

    def test_shadow_and_deletion_never_bind_an_unrelated_copy(self):
        decoys = sources(shadow=True)
        shadow = self.provider.extract(decoys)
        nodes = {node.id: node for node in shadow.nodes}
        for edge in shadow.edges:
            if not nodes[edge.source].path.startswith("unrelated/"):
                self.assertFalse(
                    nodes[edge.target].path.startswith("unrelated/"),
                    (nodes[edge.source], nodes[edge.target]),
                )
        removed = {case.target for case in EXAMPLES}
        cleaned = self.provider.extract(
            {path: data for path, data in self.sources.items() if path not in removed}
        )
        self.assertFalse(removed.intersection(node.path for node in cleaned.nodes))
        live = {node.id for node in cleaned.nodes}
        self.assertTrue(
            all(e.source in live and e.target in live for e in cleaned.edges)
        )

    def test_same_stem_native_definitions_keep_their_ranges_and_ambiguous_binding(self):
        files = {
            "unit.c": b"// source\nint cost(int n) { return n - 1; }\n",
            "unit.h": b"int cost(int n) { return n - 2; }\n",
            "main.c": b'#include "unit.h"\nint entry(void) { return cost(2); }\n',
        }
        batch = self.provider.extract(files)
        definitions = [n for n in batch.nodes if n.name == "cost"]
        self.assertEqual(
            sorted((n.path, n.start, n.end) for n in definitions),
            [("unit.c", 2, 2), ("unit.h", 1, 1)],
        )
        self.assertEqual(len({n.id for n in definitions}), 2)
        self.assertFalse([e for e in batch.edges if e.kind == "calls"])
        self.assertTrue(
            any(u.kind == "calls" and u.reason == "ambiguous" for u in batch.unresolved)
        )
        files["unit.h"] = b"int cost(int n);\n"
        unique = self.provider.extract(files)
        nodes = {n.id: n for n in unique.nodes}
        calls = [
            (nodes[e.source].path, nodes[e.target].path, e.line)
            for e in unique.edges
            if e.kind == "calls"
        ]
        self.assertEqual(calls, [("main.c", "unit.c", 2)])

    def test_preserve_shared_provider_ids_without_guessing_targets(self):
        batch = self.provider.extract(
            {
                "p.py": b"def pay(): return 2\ndef pay(): return 3\ndef test_run(): return pay()\n",
                "flags.ts": b"export function resolve(n: number): number;\nexport function resolve(n: string): string;\nexport function resolve(n: any):any {return n}\n",
                "Bank.java": b"class Bank {\n int pay(int n){return n;}\n int pay(String s){return s.length();}\n}\n",
            }
        )
        for path, name, expected in (
            ("p.py", "pay", [1, 2]),
            ("flags.ts", "resolve", [1, 2, 3]),
            ("Bank.java", "pay", [2, 3]),
        ):
            hits = [n for n in batch.nodes if n.path == path and n.name == name]
            self.assertEqual(sorted(n.start for n in hits), expected)
            self.assertEqual(len({n.id for n in hits}), len(expected))
        ambiguous = {n.id for n in batch.nodes if n.path == "p.py" and n.name == "pay"}
        self.assertFalse(
            any(e.target in ambiguous and e.kind == "calls" for e in batch.edges)
        )

    def test_supplementary_calls_require_a_real_binding(self):
        selected = {"cpp", "objc", "dart", "zig", "julia", "scala"}
        inputs = {}
        for case in EXAMPLES:
            if case.format in selected:
                inputs.update(case.files())
                inputs[case.test] = inputs[case.test].split(b"\n", 1)[1]
        batch = self.provider.extract(inputs)
        self.assertFalse(any(e.original_kind == "syntax_calls" for e in batch.edges))

    def test_module_calls_require_exported_members_and_unshadowed_receivers(self):
        for case in EXAMPLES:
            if case.format not in {"pascal", "vbnet"} or not available(case):
                continue
            with self.subTest(language=case.format):
                files = case.files(shadow=True)
                valid = self.provider.extract(files)
                nodes = {n.id: n for n in valid.nodes}
                calls = [
                    (nodes[e.source].path, nodes[e.target].path, e.line, e.confidence)
                    for e in valid.edges
                    if e.kind == "calls"
                ]
                self.assertEqual(
                    calls, [(case.test, case.target, case.line, "inferred")]
                )
                if case.format == "pascal":
                    hidden = files[case.target].replace(
                        b"function PasFee(n: Integer): Integer;", b"", 1
                    )
                    shadow = files[case.test].replace(
                        b"begin", b"var PasFee: Word;\nbegin"
                    )
                else:
                    hidden = files[case.target].replace(
                        b"Function VbFee", b"Private Function VbFee"
                    )
                    shadow = files[case.test].replace(
                        b"Dim fee", b"Dim Price As Sale\n  Dim fee"
                    )
                duplicate = {f"{case.format}/other_{case.file}": files[case.target]}
                for edit in ({case.target: hidden}, {case.test: shadow}, duplicate):
                    updated = self.provider.extract(files | edit)
                    self.assertFalse([e for e in updated.edges if e.kind == "calls"])

    def test_fortran_external_calls_are_distinct_from_array_subscripts(self):
        case = next(c for c in EXAMPLES if c.format == "fortran")
        files = case.files(shadow=True)
        source = files[case.test]
        files[case.test] = source.replace(b"integer ::", b"integer, external ::")
        batch = self.provider.extract(files)
        nodes = {n.id: n for n in batch.nodes}
        calls = [
            (nodes[e.source].path, nodes[e.target].path, e.line)
            for e in batch.edges
            if e.kind == "calls"
        ]
        self.assertEqual(calls, [(case.test, case.target, case.line)])
        files[case.test] = files[case.test].replace(
            b"end program",
            b"block\ninteger :: fortran_fee(10)\nprint *, fortran_fee(3)\nend block\n"
            b"contains\nsubroutine local()\ninteger :: fortran_fee(10)\n"
            b"print *, fortran_fee(3)\nend subroutine\nend program",
        )
        nested = self.provider.extract(files)
        self.assertEqual(
            [e.line for e in nested.edges if e.kind == "calls"], [case.line]
        )
        duplicate = files | {f"fortran/second_{case.file}": files[case.target]}
        self.assertFalse(
            [e for e in self.provider.extract(duplicate).edges if e.kind == "calls"]
        )
        files[case.test] = source.replace(b":: fortran_fee", b":: fortran_fee(10)")
        updated = self.provider.extract(files)
        self.assertFalse([e for e in updated.edges if e.kind == "calls"])

    def test_go_alias_and_typed_receiver_do_not_resolve_unknown_implementations(self):
        batch = self.provider.extract(
            {
                "go.mod": b"module example.org/shop\n\ngo 1.21\n",
                "price/store.go": (
                    b"package price\n"
                    b"type Store struct{}\n"
                    b"func (s *Store) Buy(n int) int { return n }\n"
                ),
                "cart/items.go": (
                    b'package cart\nimport p "example.org/shop/price"\n'
                    b"func Typed(s *p.Store) int { return s.Buy(2) }\n"
                    b"func Unknown(s interface{ Buy(int) int }) int { return s.Buy(2) }\n"
                ),
            }
        )
        nodes = {n.id: n.qualified_name for n in batch.nodes}
        calls = [
            (nodes[e.source], nodes[e.target], e.line, e.confidence)
            for e in batch.edges
            if e.kind == "calls"
        ]
        self.assertEqual(
            calls, [("cart.items.Typed", "price.store.Store.Buy", 3, "inferred")]
        )

    def test_interface_dispatch_stays_on_the_contract(self):
        batch = self.provider.extract(
            {
                "Clock.java": (
                    b"interface Timer { void tick(); }\n"
                    b"class Counter implements Timer { public void tick() {} }\n"
                    b"class Clock { public void next(Timer t) { t.tick(); } }\n"
                ),
                "lib.rs": (
                    b"pub mod money;\nfn cart() -> usize { money::fee(4) }\n"
                    b"fn indirect<A: Deal>(d: A) -> usize { d.fee(4) }\n"
                    b"trait Deal {fn fee(&self,n: usize) -> usize;}\n"
                ),
                "money.rs": b"pub fn fee(n: usize) -> usize {n-1}\n",
            }
        )
        nodes = {n.id: n.qualified_name for n in batch.nodes}
        calls = {
            (nodes[e.source], nodes[e.target]) for e in batch.edges if e.kind == "calls"
        }
        self.assertEqual(
            calls,
            {
                ("Clock.Clock.next", "Clock.Timer.tick"),
                ("lib.cart", "money.fee"),
                ("lib.indirect", "lib.Deal.fee"),
            },
        )
