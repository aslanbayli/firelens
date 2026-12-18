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
