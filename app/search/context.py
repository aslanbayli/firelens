"""Resolve a validated anchor, select evidence, and render one authorized snapshot."""

import sqlite3
from itertools import batched, groupby
from operator import itemgetter

from app.core.cancellation import (
    CancellationCallback,
    OperationCancelledError,
    raise_if_cancelled,
)
from app.core.context import BATCH_OVERHEAD, ContextRequest, ContextResult
from app.indexing.git import GitUnavailable
from app.indexing.git_snapshot import capture
from app.indexing.graph_provider import test_path
from app.indexing.indexer import ProgressCallback
from app.indexing.service import IndexService, warnings_for
from app.search.candidates import block, fuzzy, lexical_hits
from app.search.discovery import call_setting, code_identifier, discover
from app.search.evidence import Evidence, Selection, Traversal
from app.search.handles import Navigation
from app.search.packing import Packer
from app.search.reuse import Reuse
from app.search.review import ReviewSelection

MAX_LITERAL_LINES = 200


def literal_result(reader, packer, text, path, cancel, *, implicit=False):
    hits = reader.occurrences(text, path, MAX_LITERAL_LINES + 1, cancel)
    if not hits:
        return ContextResult(
            "no_match", notes=["No exact occurrence in the indexed scope."]
        )
    selection = Selection([], capped=len(hits) > MAX_LITERAL_LINES)
    for name, rows in groupby(hits[:MAX_LITERAL_LINES], key=itemgetter(0)):
        for lines in batched((line for _, line in rows), 8):
            node = block(reader, name, lines[0], lines[-1])
            selection.entries.append(Evidence(node, "literal", lines=lines))
        if issue := reader.file_issue(name):
            selection.notes.append(f"{name}: {issue}")
    count = f"First {MAX_LITERAL_LINES}" if selection.capped else str(len(hits))
    selection.notes.append(f"{count} matching lines in indexed scope. Text only.")
    # A complete list of textual occurrences can still lack a requested graph.
    request = packer.request
    missing = request.include or (
        implicit and (request.symbol or request.task != "locate")
    )
    return packer.pack(selection, "partial" if missing else "ok")


class ContextService:
    def __init__(self, indexes: IndexService):
        self.indexes = indexes
        self.settings = indexes.settings

    def retrieve(
        self,
        request: ContextRequest,
        *,
        as_json: bool = False,
        recipient: str = "api",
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
        try:
            if request.diff or (request.ref and request.ref[0] in "SWUswu"):
                return self._review(
                    request, repo, path, as_json, progress, cancel, recipient
                )
            with self.indexes.current(repo, cancel, progress) as reader:
                if request.queries:
                    return self._batch(
                        request, reader, path, as_json, cancel, recipient
                    )
                nav = Navigation(reader, request)
                return self._resolve(
                    request, nav, path, location, line, as_json, cancel, recipient
                )
        except GitUnavailable:
            return ContextResult(
                "unsupported",
                notes=[
                    "No usable local Git view. Check the worktree root or use native file tools."
                ],
            )
        except OperationCancelledError:
            raise
        except (OSError, RuntimeError, sqlite3.Error):
            return ContextResult(
                "unavailable",
                notes=["Index unavailable. Retry or use native file tools."],
            )

    def _batch(self, request, reader, path, as_json, cancel, recipient):
        """Resolve each query independently against the same verified generation."""
        budget = (request.budget - BATCH_OVERHEAD) // len(request.queries)
        batch = ContextResult(budget_each=budget)
        for query in request.queries:
            raise_if_cancelled(cancel)
            child = request.model_copy(
                update={"queries": None, "query": query, "budget": budget}
            )
            result = self._resolve(
                child,
                Navigation(reader, child),
                path,
                None,
                None,
                as_json,
                cancel,
                recipient,
            )
            if not result.fits(budget, as_json):
                result = ContextResult(
                    "overflow", notes=["Repeat individually with a larger budget."]
                )
            if result.status != "ok":
                batch.status = "partial"
            batch.results.append(result)
        return batch

    def _review(self, request, repo, path, as_json, progress, cancel, recipient):
        if request.diff:
            view = (
                "S" if request.diff == "staged" else ("U" if request.untracked else "W")
            )
        else:
            view = request.ref[0].upper()
        review = capture(repo.root, view, self.settings.limits, cancel)
        revision = "|".join(review.identity)
        if request.ref:
            historical = request.ref[0].islower()
            snapshot = review.before if historical else review.after
            with self.indexes.view(
                repo, "H" if historical else view, snapshot, cancel, progress
            ) as reader:
                nav = Navigation(reader, request, request.ref[0], revision)
                if (
                    review.identity
                    != capture(repo.root, view, self.settings.limits, cancel).identity
                ):
                    return ContextResult(
                        "stale", notes=["Git view changed. Repeat the review."]
                    )
                return self._resolve(
                    request, nav, path, None, None, as_json, cancel, recipient
                )
        with (
            self.indexes.view(repo, "H", review.before, cancel, progress) as before,
            self.indexes.view(repo, view, review.after, cancel, progress) as after,
        ):
            nav = Navigation(after, request, view, revision)
            prior = Navigation(before, request, view.lower(), revision)
            if nav.position(request.cursor) is None:
                return ContextResult(
                    "stale", notes=["Git view changed. Repeat without cursor."]
                )
            selection = ReviewSelection(review, before, after, request, cancel).select(
                path
            )
            if (
                review.identity
                != capture(repo.root, view, self.settings.limits, cancel).identity
            ):
                return ContextResult(
                    "stale", notes=["Git view changed. Repeat the review."]
                )
            if not selection.entries:
                return ContextResult(
                    "no_match", notes=["No reviewable changes.", *selection.notes[:1]]
                )
            reuse = Reuse.begin(self.settings, request, nav, recipient, cancel)
            packer = Packer(after, request, nav, as_json, cancel, prior, reuse)
            return packer.pack(selection, "partial" if selection.notes else "ok")

    def _resolve(self, request, nav, path, location, line, as_json, cancel, recipient):
        reader = nav.reader
        reuse = Reuse.begin(self.settings, request, nav, recipient, cancel)
        packer = Packer(reader, request, nav, as_json, cancel, reuse=reuse)
        if nav.position(request.cursor) is None:
            return ContextResult(
                "stale", notes=["Cursor expired. Repeat without cursor."]
            )
        if request.literal:
            return literal_result(reader, packer, request.literal, path, cancel)
        weak = False
        focus = {}
        if request.ref:
            node, line = nav.resolve(request.ref) or (None, None)
            if not node or (
                path and node.path != path and not node.path.startswith(path + "/")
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
                node = reader.at(location, line)
                if not node and request.task == "understand":
                    node = reader.module(location)
                node = node or block(
                    reader, location, max(1, line - 2), min(info[1], line + 4)
                )
                nodes = [node]
        else:
            query = request.symbol or request.query
            nodes = reader.exact(query, path, 101)
            if (
                not nodes
                and request.task == "understand"
                and request.query
                and (not path or query == path or query.startswith(path + "/"))
                and (info := reader.file_info(query))
            ):
                nodes = [reader.module(query) or block(reader, query, 1, info[1])]
            if not nodes:
                weak = True
                if code_identifier(query):
                    return literal_result(
                        reader, packer, query, path, cancel, implicit=True
                    )
                if request.query:
                    selection = discover(reader, request, path, cancel)
                    if selection is not None:
                        if not selection.entries:
                            return ContextResult(
                                "no_match", notes=["No matching indexed evidence."]
                            )
                        first = selection.entries[0]
                        issue = reader.file_issue(first.node.path)
                        if issue:
                            selection.notes.insert(0, f"{first.node.path}: {issue}")
                        missing = request.include and first.role == "match"
                        return packer.pack(
                            selection, "partial" if issue or missing else "ok"
                        )
                    hits = lexical_hits(
                        reader,
                        query,
                        path,
                        20,
                        distinct_files=not path or not reader.file_info(path),
                    )
                    nodes = [node for node, _ in hits]
                    focus = {node.id: line for node, line in hits}
                if not nodes and " " not in query:
                    nodes = fuzzy(reader, query, path, self.settings, 10, cancel)
        if not nodes:
            notes = ["Try native search or a source location."]
            if location:
                notes = [
                    "No indexed source at this line. Try a text query or a native read."
                ]
            if path and (issue := reader.file_issue(path)):
                notes.insert(0, issue)
            if not reader.metadata["fts5"] and request.query:
                notes.insert(0, "FTS5 unavailable.")
            return ContextResult("no_match", notes=notes)
        if weak:
            prefer_tests = (
                request.task == "test" and not request.include and bool(focus)
            )
            if prefer_tests:
                nodes.sort(key=lambda node: not test_path(node.path))
            selection = Selection([])
            for node in nodes:
                label = (
                    "test path heuristic"
                    if prefer_tests and test_path(node.path)
                    else "candidate"
                )
                selection.entries.append(
                    Evidence(node, "match", label, focus=focus.get(node.id))
                )
            if issue := reader.file_issue(nodes[0].path):
                selection.notes.append(f"{nodes[0].path}: {issue}")
            missing = request.symbol or request.include
            return packer.pack(selection, "partial" if issue or missing else "ok")
        if len(nodes) > 1:
            selection = Selection(
                [Evidence(n, "alternative") for n in nodes[:100]],
                capped=len(nodes) > 100,
            )
            return packer.pack(selection, "ambiguous")
        if request.expand:
            selection = packer.expansion(nodes[0], line)
            if not selection.entries:
                return ContextResult(
                    "no_match",
                    notes=["No matching lines recognized. Try expand=implementation."],
                )
        else:
            selection = Traversal(reader, cancel).select(nodes[0], request, line)
        if request.task == "understand" and not request.include and not request.expand:
            setting = call_setting(reader, selection, cancel)
            if setting and all(e.node.id != setting.node.id for e in selection.entries):
                selection.entries.append(setting)
        if issue := reader.file_issue(nodes[0].path):
            selection.notes.append(f"{nodes[0].path}: {issue}")
        for warning in warnings_for(reader.metadata):
            if warning.startswith(("Graphify ", "SQLite ")):
                selection.notes.append(warning)
        return packer.pack(selection, "partial" if issue else "ok")
