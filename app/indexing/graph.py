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
    name = "python_ast@2"

    def extract(
        self, sources: Sources, cancel: CancellationCallback | None = None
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
            doc = adapter.analyze(
                SourceFile(path, "python", data.decode("utf-8", "replace"))
            )
            if doc.diagnostics:
                batch.diagnostics.append(f"{path}: parse failed, lexical evidence only")
                continue
            batch.capabilities["python"] = "structural"
            kinds = {symbol.qualified_name: symbol.kind for symbol in doc.symbols}
            for item in doc.graph_nodes:
                if item.node_kind in {"file", "test_file"}:
                    continue
                kind = kinds.get(item.symbol_qualified_name, "file")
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
