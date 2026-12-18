"""Conservative Python AST fallback for installations without Graphify."""

from collections import Counter, defaultdict

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.indexing.analysis import SourceFile
from app.indexing.graph_provider import (
    Declaration,
    GraphBatch,
    Relationship,
    Sources,
    Unresolved,
    declaration_id,
    test_declaration,
)
from app.indexing.languages import language_for
from app.indexing.python_adapter import PythonAdapter


class PythonProvider:
    name = "python_ast@3"

    def can_reuse(self, previous, current) -> bool:
        return False

    def extract(
        self,
        sources: Sources,
        cancel: CancellationCallback | None = None,
        *,
        fragments: dict[str, bytes] | None = None,
    ) -> GraphBatch:
        batch = GraphBatch(self.name)
        adapter = PythonAdapter()
        facts = []
        by_name = defaultdict(list)
        counts = Counter()
        for path, data in sorted(sources.items()):
            raise_if_cancelled(cancel)
            language = language_for(path)
            if language != "python":
                if language:
                    batch.capabilities[language] = "lexical"
                continue
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                batch.issue(path, "invalid UTF-8, lexical evidence only")
                continue
            doc = adapter.analyze(SourceFile(path, "python", text))
            if doc.diagnostics:
                batch.issue(path, "parse failed, lexical evidence only")
                continue
            batch.capabilities["python"] = "structural"
            symbols = {
                (symbol.qualified_name, symbol.start_line): symbol
                for symbol in doc.symbols
            }
            for item in doc.graph_nodes:
                if item.node_kind in {"file", "test_file"}:
                    continue
                symbol = symbols.get((item.symbol_qualified_name, item.start_line))
                kind = symbol.kind if symbol else "file"
                name = item.qualified_name
                key = declaration_id(path, "python", kind, name, counts[name])
                counts[name] += 1
                node = Declaration(
                    key,
                    name,
                    path,
                    "python",
                    kind,
                    item.name,
                    name,
                    item.start_line,
                    item.end_line,
                    test_declaration(path, item.name),
                    symbol.start_byte if symbol else None,
                    symbol.end_byte if symbol else None,
                    symbol.signature_end if symbol else None,
                )
                batch.nodes.append(node)
                by_name[name].append(node)
            facts.extend(doc.graph_facts)
        for fact in facts:
            raise_if_cancelled(cancel)
            owners = by_name.get(fact.source_reference, [])
            if len(owners) != 1 or fact.edge_kind == "tests":
                continue
            source = owners[0]
            if fact.target_qualified_hint:
                targets = by_name.get(fact.target_qualified_hint, [])
            else:
                targets = []
                scope = fact.source_scope.split(".")
                while scope and not targets:
                    targets = by_name.get(".".join([*scope, fact.target_reference]), [])
                    scope.pop()
            if len(targets) != 1:
                batch.unresolved.append(
                    Unresolved(
                        source.id,
                        fact.edge_kind,
                        fact.start_line,
                        fact.target_reference[:256],
                        "ambiguous" if targets else "unresolved",
                    )
                )
                continue
            batch.edges.append(
                Relationship(
                    source.id,
                    targets[0].id,
                    fact.edge_kind,
                    fact.start_line,
                    "inferred",
                    fact.edge_kind,
                    self.name,
                    fact.hint_resolution_method or "same_scope",
                )
            )
        return batch
