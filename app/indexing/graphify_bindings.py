"""Conservative repairs for measured gaps in the pinned directed graph."""

import posixpath
from collections import defaultdict
from pathlib import PurePosixPath

from app.indexing.graph_provider import (
    Declaration,
    GraphBatch,
    Relationship,
    Unresolved,
)

WEB = {"javascript", "typescript", "vue", "svelte", "astro"}
NATIVE = {"c", "cpp", "objc"}
LOCAL_MODULES = {"fortran", "pascal", "vbnet"}


def compatible(source: Declaration, target: Declaration, kind: str) -> bool:
    if source.path == target.path:
        return True
    if kind == "contains":
        return False
    languages = {source.language, target.language}
    return len(languages) == 1 or languages <= WEB or languages <= NATIVE


def _local(path, target):
    # Never resolve through the filesystem or interpret a URI as a module.
    if not target or target.startswith("/") or "\\" in target or ":" in target:
        return ""
    return posixpath.normpath(posixpath.join(posixpath.dirname(path), target))


def _records(info, key, count, lines):
    rows = info.get(key)
    if not isinstance(rows, list):
        return
    for row in rows:
        if not isinstance(row, list) or len(row) != count:
            continue
        if type(row[0]) is not int or not 1 <= row[0] <= lines:
            continue
        if all(
            isinstance(v, str) and len(v) <= 4096 and v.isprintable() for v in row[1:]
        ):
            yield row


class LocalBindings:
    """Resolve only through manifest-owned imports, packages or declared headers."""

    def __init__(self, batch: GraphBatch, facts: dict, lines: dict):
        self.batch = batch
        self.facts = facts
        self.lines = lines
        self.files = {}
        self.declarations = defaultdict(list)
        self.named = defaultdict(list)
        self.packages = defaultdict(list)
        self.exported = defaultdict(list)
        self.local_exports = defaultdict(list)
        for node in batch.nodes:
            if node.kind == "file":
                self.files[node.path] = node
                continue
            self.declarations[node.path].append(node)
            self.named[node.path, node.name].append(node)
            if node.language in {"java", "kotlin", "scala"} and node.kind != "method":
                package = facts.get(node.path, {}).get("package", "")
                if isinstance(package, str):
                    self.packages[node.language, f"{package}.{node.name}"].append(node)
        self.ambiguous = {
            node.id
            for nodes in self.packages.values()
            if len({node.path for node in nodes}) > 1
            for node in nodes
        }
        for path, module in self.files.items():
            if module.language in LOCAL_MODULES:
                for line, label in _records(
                    facts.get(path, {}), "exports", 2, lines[path]
                ):
                    name = label.rsplit(".", 1)[-1]
                    for candidate in self.named[path, name]:
                        if candidate.start == line:
                            key = (
                                module.language,
                                PurePosixPath(path).parent,
                                label.casefold(),
                            )
                            self.local_exports[key].append(candidate)
            if module.language == "cpp":
                for line, label in _records(
                    facts.get(path, {}), "exports", 2, lines[path]
                ):
                    for candidate in self.named[path, label.rsplit("::", 1)[-1]]:
                        if candidate.start == line:
                            self.exported[label].append(candidate)

    def _add(self, source, target, kind, line):
        if source.id == target.id or target.id in self.ambiguous:
            return
        key = source.id, target.id, kind, line
        if key in self.seen:
            return
        self.seen.add(key)
        confidence = "inferred" if kind == "calls" else "explicit"
        self.batch.edges.append(
            Relationship(
                source.id,
                target.id,
                kind,
                line,
                confidence,
                "syntax_" + kind,
                "firelens.tree-sitter@1",
                "INFERRED" if kind == "calls" else "EXTRACTED",
            )
        )

    def _imports(self, module, info):
        path = module.path
        for line, label, alias in _records(info, "bindings", 3, self.lines[path]):
            if module.language == "scala":
                targets = self.packages["scala", label]
                if len(targets) == 1:
                    target = targets[0]
                    self._add(module, target, "imports", line)
                    yield target.path, target.name
                continue
            relative, _, fragment = label.partition("#")
            target_path = _local(path, relative) if relative else path
            target = self.files.get(target_path)
            if not target:
                continue
            if module.language == "html":
                if fragment:
                    targets = self.named[target_path, fragment]
                    if len(targets) != 1:
                        continue
                    target = targets[0]
                self._add(module, target, "references", line)
            elif compatible(module, target, "imports"):
                self._add(module, target, "imports", line)
                yield target_path, alias

    def callback_calls(self, sites, nodes):
        """Require Graphify to resolve the same named import as the test syntax."""
        names = defaultdict(list)
        callbacks = set()
        for path, module in self.files.items():
            info = self.facts.get(path, {})
            if not info.get("named_imports"):
                continue
            for span in info.get("spans", ()):
                if (
                    isinstance(span, dict)
                    and span.get("callback") is True
                    and type(span.get("start")) is int
                    and isinstance(span.get("name"), str)
                ):
                    callbacks.add((path, span["start"], span["name"]))
            for line, original, local in _records(
                info, "named_imports", 3, self.lines[path]
            ):
                names[module.id, line, original].append(local)
        if not names:
            return
        targets = defaultdict(set)
        for edge in self.batch.edges:
            if edge.kind != "imports" or edge.confidence != "explicit":
                continue
            target = nodes[edge.target]
            if target.kind != "function" or target.language not in WEB:
                continue
            for local in names.get((edge.source, edge.line, target.name), ()):
                targets[nodes[edge.source].path, local].add(target)
        for (source_id, line), calls in sites.items():
            source = nodes[source_id]
            if (source.path, source.start, source.name) not in callbacks:
                continue
            for index, (name, shadowed) in enumerate(calls):
                candidates = targets.get((source.path, name), ())
                if not shadowed and len(candidates) == 1:
                    target = next(iter(candidates))
                    self._add(source, target, "calls", line)
                    # Reconcile aliases against the exported name on this edge.
                    calls[index] = (target.name, False)

    def _destinations(self, module, imports, call):
        language = module.language
        if language in LOCAL_MODULES:
            key = language, PurePosixPath(module.path).parent, call.casefold()
            yield from self.local_exports[key]
        elif language == "cpp":
            # A qualified invocation must have both a visible prototype and
            # a unique definition. A filename or short-name match cannot bind it.
            for header, _ in imports:
                info = self.facts.get(header, {})
                if any(
                    label == call
                    for _, label in _records(info, "exports", 2, self.lines[header])
                ):
                    yield from self.exported[call]
                    return
        elif language == "objc":
            owner, _, method = call.partition(".")
            for header, _ in imports:
                if (
                    not self.named[header, owner]
                    or not self.named[header, "+" + method]
                ):
                    continue
                for ext in (".m", ".mm"):
                    implementation = str(PurePosixPath(header).with_suffix(ext))
                    for node in self.named[implementation, method]:
                        if node.qualified_name.endswith("." + call):
                            yield node
        elif language in {"zig", "scala"}:
            alias, _, name = call.partition(".")
            if not alias or not name:
                return
            for path, bound in imports:
                if alias == bound:
                    for node in self.named[path, name]:
                        if language == "zig" or node.qualified_name.endswith(
                            "." + call
                        ):
                            yield node
        elif language in {"julia", "dart"}:
            if self.named[module.path, call]:
                return
            for path, _ in imports:
                for node in self.named[path, call]:
                    if node.kind == "function":
                        yield node

    def apply(self):
        self.seen = {(e.source, e.target, e.kind, e.line) for e in self.batch.edges}
        for path, module in self.files.items():
            info = self.facts.get(path, {})
            imports = list(self._imports(module, info))
            for line, call in _records(info, "uses", 2, self.lines[path]):
                enclosing = [
                    node
                    for node in self.declarations[path]
                    if node.end and node.start <= line <= node.end
                ]
                if not enclosing:
                    continue
                source = min(enclosing, key=lambda n: (n.end - n.start, n.start))
                candidates = set(self._destinations(module, imports, call))
                if len(candidates) == 1:
                    self._add(source, candidates.pop(), "calls", line)
                elif len(candidates) > 1:
                    self.batch.unresolved.append(
                        Unresolved(source.id, "calls", line, call, "ambiguous")
                    )
