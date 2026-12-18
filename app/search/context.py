"""Resolve a validated anchor, select evidence, and render one authorized snapshot."""

import sqlite3

from app.core.cancellation import (
    CancellationCallback,
    OperationCancelledError,
    raise_if_cancelled,
)
from app.core.context import ContextRequest, ContextResult
from app.indexing.indexer import ProgressCallback
from app.indexing.service import IndexService, warnings_for
from app.search.candidates import block, fuzzy, lexical
from app.search.evidence import Evidence, Selection, Traversal
from app.search.handles import Navigation
from app.search.packing import Packer


class ContextService:
    def __init__(self, indexes: IndexService):
        self.indexes = indexes
        self.settings = indexes.settings

    def retrieve(
        self,
        request: ContextRequest,
        *,
        as_json: bool = False,
        progress: ProgressCallback | None = None,
        cancel: CancellationCallback | None = None,
    ) -> ContextResult:
        raise_if_cancelled(cancel)
        resolver = self.indexes.resolver
        path = resolver.validate_path_filter(request.path)
        location, line = None, None
        if request.at:
            raw_path, raw_line = request.at.rsplit(":", 1)
            location = resolver.validate_path_filter(raw_path)
            line = int(raw_line)
            if not location or (
                path and location != path and not location.startswith(path + "/")
            ):
                raise ValueError("Location is outside the requested scope")
        repository = request.repository
        if repository is None:
            if len(self.settings.allowed_roots) != 1:
                raise ValueError("Specify a repository under one of the allowed roots")
            repository = self.settings.allowed_roots[0]
        repo = resolver.resolve(repository)
        if request.diff:
            return ContextResult("unsupported", notes=["Use local git diff."])
        try:
            with self.indexes.current(repo, cancel, progress) as reader:
                nav = Navigation(reader, request)
                packer = Packer(reader, request, nav, as_json, cancel)
                if nav.position(request.cursor) is None:
                    return ContextResult(
                        "stale", notes=["Cursor expired. Repeat without cursor."]
                    )
                weak = False
                if request.ref:
                    node = nav.resolve(request.ref)
                    if not node or (
                        path
                        and node.path != path
                        and not node.path.startswith(path + "/")
                    ):
                        return ContextResult(
                            "stale",
                            notes=["Reference expired. Locate the symbol again."],
                        )
                    nodes = [node]
                elif location:
                    info = reader.file_info(location)
                    nodes = []
                    if info and line <= info[1]:
                        node = reader.at(location, line) or block(
                            reader, location, max(1, line - 2), min(info[1], line + 4)
                        )
                        nodes = [node]
                else:
                    query = request.symbol or request.query
                    nodes = reader.exact(query, path, 101)
                    if not nodes:
                        weak = True
                        if request.query:
                            nodes = lexical(reader, query, path, 20)
                        if not nodes and " " not in query:
                            nodes = fuzzy(
                                reader, query, path, self.settings, 10, cancel
                            )
                if not nodes:
                    notes = ["Try native search or a source location."]
                    if not reader.metadata["fts5"] and request.query:
                        notes.insert(0, "FTS5 unavailable.")
                    return ContextResult("no_match", notes=notes)
                if weak:
                    selection = Selection(
                        [Evidence(n, "match", "candidate") for n in nodes]
                    )
                    return packer.pack(selection, "partial")
                if len(nodes) > 1:
                    selection = Selection(
                        [Evidence(n, "alternative") for n in nodes[:100]],
                        capped=len(nodes) > 100,
                    )
                    return packer.pack(selection, "ambiguous")
                selection = Traversal(reader, cancel).select(nodes[0], request, line)
                for warning in warnings_for(reader.metadata):
                    if warning.startswith(
                        (nodes[0].path + ":", "Graphify ", "SQLite ")
                    ):
                        selection.notes.append(warning)
                return packer.pack(selection)
        except OperationCancelledError:
            raise
        except (OSError, RuntimeError, sqlite3.Error):
            return ContextResult(
                "unavailable",
                notes=["Index unavailable. Retry or use native file tools."],
            )
