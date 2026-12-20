"""Compatibility search built on the same snapshot and typed graph as context."""

import time
from pathlib import Path

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.core.context import ContextRequest
from app.core.models import SearchRequest, SearchResponse, SearchResult
from app.indexing.service import IndexService, warnings_for
from app.search.candidates import block, fuzzy, lexical
from app.search.discovery import code_identifier, discover
from app.search.limits import MAX_FUZZY_QUERY_CHARS, bounded_symbol_name


class SearchService:
    def __init__(self, indexes: IndexService):
        self.indexes = indexes
        self.settings = indexes.settings

    def search(
        self,
        repository_path: str | Path,
        request: SearchRequest,
        cancellation_callback: CancellationCallback | None = None,
    ) -> SearchResponse:
        start = time.perf_counter()
        repo = self.indexes.resolver.resolve(repository_path)
        path = self.indexes.resolver.validate_path_filter(request.path)
        query, mode, limit = request.query, request.request_mode, request.top_k
        if (
            limit > self.settings.max_top_k
            or request.max_snippet_chars > self.settings.max_snippet_chars
        ):
            raise ValueError("Request exceeds configured output limits")
        if mode == "fuzzy" and len(query) > MAX_FUZZY_QUERY_CHARS:
            raise ValueError("Fuzzy queries must be at most 256 characters")
        with self.indexes.current(repo, cancellation_callback, refresh=False) as reader:
            warnings = warnings_for(reader.metadata)
            nodes = (
                reader.exact(query, path, limit)
                if mode in {"auto", "exact", "graph"}
                else []
            )
            evidence = {n.id: "exact" for n in nodes}
            if mode == "auto" and nodes:
                mode = "exact"
            if not nodes and mode == "auto" and code_identifier(query):
                nodes = [
                    block(reader, name, line, line)
                    for name, line in reader.occurrences(
                        query, path, limit, cancellation_callback
                    )
                ]
                evidence = {n.id: "literal" for n in nodes}
                mode = "lexical"
            elif not nodes and mode in {"auto", "lexical", "graph"}:
                selection = None
                if mode == "auto":
                    selection = discover(
                        reader, ContextRequest(query=query), path, cancellation_callback
                    )
                if selection is not None:
                    nodes = [entry.node for entry in selection.entries]
                    mode = "lexical"
                else:
                    nodes = lexical(reader, query, path, limit)
                evidence = {n.id: "lexical" for n in nodes}
                if mode == "auto" and nodes:
                    mode = "lexical"
            if mode in {"auto", "fuzzy"}:
                if len(query) <= MAX_FUZZY_QUERY_CHARS and (
                    mode == "fuzzy" or " " not in query
                ):
                    mode = "fuzzy"
                    nodes = fuzzy(
                        reader, query, path, self.settings, limit, cancellation_callback
                    )
                    evidence = {n.id: "fuzzy" for n in nodes}
                else:
                    mode = "lexical"
            if mode == "graph" and len(nodes) == 1 and evidence[nodes[0].id] == "exact":
                seed = nodes[0]
                for direction in ("incoming", "outgoing"):
                    for item in reader.neighbors(
                        seed.id,
                        ("calls", "inherits", "references", "imports"),
                        direction,
                        20,
                    ):
                        other = item.node
                        if other.id in evidence or (
                            path
                            and other.path != path
                            and not other.path.startswith(path + "/")
                        ):
                            continue
                        nodes.append(other)
                        evidence[other.id] = (
                            f"{direction} {item.edge.kind} ({item.edge.confidence})"
                        )
            remaining = self.settings.max_total_snippet_chars
            results = []
            for node in nodes[:limit]:
                raise_if_cancelled(cancellation_callback)
                lines = reader.source(node.path).decode("utf-8", "replace").split("\n")
                snippet = "\n".join(lines[node.start - 1 : node.end or node.start])
                truncated = len(snippet) > min(request.max_snippet_chars, remaining)
                if truncated:
                    snippet = lines[node.start - 1][
                        : min(request.max_snippet_chars, remaining)
                    ]
                remaining -= len(snippet)
                results.append(
                    SearchResult(
                        id=node.id,
                        result_type=node.kind
                        if node.kind in {"file", "block"}
                        else "symbol",
                        file_path=node.path,
                        start_line=node.start,
                        end_line=node.end,
                        symbol_name=bounded_symbol_name(node.qualified_name),
                        language=node.language,
                        snippet=snippet,
                        snippet_truncated=truncated,
                        mode=mode,
                        evidence=evidence[node.id],
                    )
                )
            if any(hit.snippet_truncated for hit in results):
                warnings.append(
                    "Reduced oversized source to its declaration or location. Expand with firelens context."
                )
        return SearchResponse(
            original_query=query,
            requested_mode=request.request_mode,
            mode=mode,
            elapsed_time=time.perf_counter() - start,
            ranked_results=results,
            warnings=warnings,
        )
