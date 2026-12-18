"""The single boundary between FireLens and the pinned Graphify distribution."""

import importlib.metadata
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath, PureWindowsPath

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.indexing.graph_provider import (
    Declaration,
    GraphBatch,
    ProviderError,
    Relationship,
    Sources,
    Unresolved,
    declaration_id,
    module_name,
    test_declaration,
    test_path,
)
from app.indexing.graphify_bindings import LocalBindings, compatible
from app.indexing.graphify_cache import MAX_CACHE, MAX_ENTRY, read_entries
from app.indexing.languages import TEXT_ONLY, language_for

VERSION = "0.9.130"
MAX_OUTPUT = 128 * 1024 * 1024
RELATIONS = {
    "imports": "imports",
    "imports_from": "imports",
    "re_exports": "imports",
    "inherits": "inherits",
    "extends": "inherits",
    "implements": "inherits",
    "calls": "calls",
    "uses": "references",
    "references": "references",
    "depends_on": "references",
    "reads_from": "references",
    "writes_to": "references",
    "instantiates": "calls",
    "overrides": "overrides",
    "contains": "contains",
    "defines": "contains",
    "method": "contains",
}


def _safe_path(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return (
        bool(parts)
        and len(path) <= 4096
        and not PureWindowsPath(path).drive
        and "\\" not in path
        and not path.startswith("/")
        and ".." not in parts
        and "/".join(parts) == path
        and not any(ord(char) < 32 for char in path)
        and all(part not in {".git", ".env", ".env.local"} for part in parts)
    )


def _label(value: object, limit: int = 8192) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable()


def _line(value: object, maximum: int) -> int | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"L([1-9][0-9]{0,7})(?:-L?([1-9][0-9]{0,7}))?", value)
    if match:
        start = int(match[1])
        if start <= int(match[2] or match[1]) <= maximum:
            return start
    return None


def _boundary(content: bytes, offset: int) -> bool:
    # Staged files are valid UTF-8. No source slice may split a code point.
    return offset == len(content) or content[offset] & 0xC0 != 0x80


def _span_index(facts: dict, content: bytes, lines: int) -> dict:
    index = defaultdict(list)
    if not facts.get("spans"):
        return index
    starts = [0, *(match.end() for match in re.finditer(b"\n", content))]
    for span in facts.get("spans", []):
        if not isinstance(span, dict):
            continue
        fields = ("start", "at", "end", "start_byte", "end_byte")
        if not all(type(span.get(key)) is int for key in fields):
            continue
        if not 1 <= span["start"] <= span["at"] <= span["end"] <= lines:
            continue
        first, last = span["start_byte"], span["end_byte"]
        if (
            not 0 <= first < last <= len(content)
            or not _boundary(content, first)
            or not _boundary(content, last)
            or bisect_right(starts, first) != span["start"]
            or bisect_right(starts, last - 1) != span["end"]
        ):
            continue
        if not _label(span.get("name")) or span.get("kind") not in (
            "class",
            "function",
            "element",
            "selector",
            "symbol",
        ):
            continue
        scope = span.get("scope")
        if (
            not isinstance(scope, list)
            or len(scope) > 64
            or not all(_label(part) for part in scope)
        ):
            continue
        signature = span.get("signature_end")
        if (
            type(signature) is not int
            or not first < signature <= last
            or not _boundary(content, signature)
            or bisect_right(starts, signature) < span["at"]
        ):
            span = dict(span, signature_end=None)
        index[span["name"]].append(span)
    return index


def _declarations(raw, sources, batch, lines, facts):
    spans = {
        path: _span_index(facts.get(path, {}), body, lines[path])
        for path, body in sources.items()
    }
    parents = defaultdict(set)
    labels = defaultdict(set)
    parent_ids = set()
    nodes = defaultdict(list)
    counts = Counter()
    rejected = 0
    for item in raw["edges"]:
        if not isinstance(item, dict) or item.get("relation") != "method":
            continue
        if keys := _edge_keys(item):
            source, target = keys
            parents[target].add(source)
            parent_ids.add(source)
    for item in raw["nodes"]:
        if (
            isinstance(item, dict)
            and _label(item.get("id"))
            and _label(item.get("label"))
            and _label(item.get("source_file"), 4096)
            and item["source_file"] in sources
        ):
            name = item["label"].removeprefix(".").removesuffix("()")
            labels[item["source_file"], item["id"]].add(name)
    for item in raw["nodes"]:
        if not isinstance(item, dict):
            rejected += 1
            continue
        path, key = item.get("source_file"), item.get("id")
        if (
            not _label(path, 4096)
            or path not in sources
            or not _label(key)
            or not _label(item.get("label"))
        ):
            rejected += 1
            continue
        if item.get("file_type") != "code":
            continue
        location = _line(item.get("source_location"), lines[path])
        if location is None:
            rejected += 1
            continue
        name = item["label"].removeprefix(".").removesuffix("()")
        language = language_for(path)
        if not name or not language or language in TEXT_ONLY:
            continue
        file_node = item["label"] in {path, PurePosixPath(path).name}
        owner = None
        if len(parents.get(key, ())) == 1:
            parent = next(iter(parents[key]))
            owners = labels.get((path, parent), ())
            if len(owners) == 1:
                owner = next(iter(owners))
        matches = [
            span
            for span in spans[path].get(name, ())
            if span["at"] == location or span["start"] == location
        ]
        if owner and len(matches) > 1:
            matches = [span for span in matches if span["scope"][-1:] == [owner]]
        if language == "dart" and not file_node and not matches:
            # The upstream regex also matches invocation statements.
            continue
        if not file_node and not (
            matches
            or key in parents
            or item.get("_callable")
            or key in parent_ids
            or item.get("metadata")
            or item["label"].endswith("()")
        ):
            continue
        if file_node:
            kind, qualified = "file", module_name(path)
            start, end = 1, lines[path]
            span = {}
        else:
            span = matches[0] if len(matches) == 1 else {}
            scope = span.get("scope") or ([owner] if owner else [])
            kind = span.get(
                "kind", "class" if item.get("_callable_class") else "symbol"
            )
            if (owner or (scope and language in {"go", "objc"})) and kind != "class":
                kind = "method"
            if language in {"lua", "terraform"} and "." in name:
                prefix, _, name = name.rpartition(".")
                scope = [*scope, prefix]
            if language == "erlang":
                name = re.sub(r"/\d+$", "", name)
            if language == "objc" and kind == "method":
                name = name.lstrip("+-") or name
            qualified = ".".join((module_name(path), *scope, name))
            start, end = span.get("start", location), span.get("end")
        identity = (path, language, kind, qualified)
        is_test = span.get("test")
        if type(is_test) is not bool:
            is_test = not file_node and test_declaration(path, name)
        node = Declaration(
            declaration_id(*identity, counts[identity]),
            key,
            path,
            language,
            kind,
            name,
            qualified,
            start,
            end,
            is_test,
            span.get("start_byte"),
            span.get("end_byte"),
            span.get("signature_end"),
        )
        counts[identity] += 1
        nodes[key].append(node)
        batch.nodes.append(node)
    if rejected:
        batch.diagnostics.append(f"Ignored {rejected} invalid or external graph nodes")
    return nodes


def _edge_keys(item: dict) -> tuple[str, str] | None:
    source, target = item.get("source"), item.get("target")
    if not _label(source) or not _label(target):
        return None
    if "_src" in item or "_tgt" in item:
        original = (item.get("_src"), item.get("_tgt"))
        if original not in ((source, target), (target, source)):
            return None
        return original
    return source, target


def normalize(raw: dict, sources: Sources) -> GraphBatch:
    """Validate source ownership and preserve directed, parallel evidence."""
    if not isinstance(raw, dict) or not all(
        isinstance(raw.get(k), list) for k in ("nodes", "edges")
    ):
        raise ProviderError("Invalid structural output")
    batch = GraphBatch(GraphifyProvider.name)
    batch.versions = raw.get("versions", {})
    lines = {
        path: max(1, content.count(b"\n") + int(not content.endswith(b"\n")))
        for path, content in sources.items()
    }
    facts = raw.get("facts", {})
    if not isinstance(facts, dict) or any(
        not isinstance(value, dict)
        or not isinstance(value.get("spans", []), list)
        or not isinstance(value.get("calls", []), list)
        for value in facts.values()
    ):
        raise ProviderError("Invalid syntax facts")
    if not isinstance(raw.get("failed", []), list) or not isinstance(
        batch.versions, dict
    ):
        raise ProviderError("Invalid provider metadata")
    for path, info in facts.items():
        if path in sources and info.get("missing_grammar"):
            batch.issue(path, "optional grammar unavailable, ranges may be missing")
    failed = {
        path
        for path, info in facts.items()
        if path in sources and info.get("parse_error")
    }
    for path in raw.get("failed", []):
        if isinstance(path, str) and path in sources:
            failed.add(path)
    for path in sorted(failed):
        batch.issue(path, "parse failed or incomplete, lexical evidence only")
    eligible = {path: body for path, body in sources.items() if path not in failed}
    nodes = _declarations(raw, eligible, batch, lines, facts)
    bindings = LocalBindings(batch, facts, lines)
    seen = set()
    for item in raw["edges"]:
        if not isinstance(item, dict):
            continue
        keys = _edge_keys(item)
        relation = item.get("relation")
        if keys is None or not _label(relation, 64) or relation not in RELATIONS:
            continue
        source, target = keys
        if len(nodes.get(source, ())) != 1:
            continue
        caller = nodes[source][0]
        if item.get("source_file") != caller.path:
            continue
        line = _line(item.get("source_location"), lines[caller.path])
        if item.get("source_location") and line is None:
            continue
        kind = RELATIONS[relation]
        classification = item.get("confidence")
        if len(nodes.get(target, ())) != 1 or classification not in (
            "EXTRACTED",
            "INFERRED",
        ):
            reason = "ambiguous" if target in nodes else "external or unresolved"
            batch.unresolved.append(Unresolved(caller.id, kind, line, target, reason))
            continue
        callee = nodes[target][0]
        if (
            caller.path != callee.path and callee.id in bindings.ambiguous
        ) or not compatible(caller, callee, kind):
            batch.unresolved.append(
                Unresolved(
                    caller.id, kind, line, target, "ambiguous or unbound language"
                )
            )
            continue
        confidence = "explicit" if classification == "EXTRACTED" else "inferred"
        locations = [line]
        repeated = item.get("also_seen")
        for other in repeated if isinstance(repeated, list) else ():
            if isinstance(other, dict) and other.get("source_file") == caller.path:
                extra = _line(other.get("source_location"), lines[caller.path])
                if extra:
                    locations.append(extra)
        for location in locations:
            if (
                kind == "calls"
                and location
                and caller.end
                and not caller.start <= location <= caller.end
            ):
                continue
            edge = Relationship(
                caller.id,
                callee.id,
                kind,
                location,
                confidence,
                relation,
                batch.provider,
                classification,
            )
            if edge not in seen:
                seen.add(edge)
                batch.edges.append(edge)
    bindings.apply()
    _reconcile_calls(batch, facts, lines, bindings)
    for path in sources:
        language = language_for(path)
        if language:
            batch.capabilities[language] = "lexical"
    for node in batch.nodes:
        if node.kind != "file":
            batch.capabilities[node.language] = "structural"
    return batch


def _call_sites(batch, facts, lines):
    """Map syntax calls back to unambiguous declarations in the original file."""
    declarations = defaultdict(list)
    for node in batch.nodes:
        declarations[node.path, node.qualified_name].append(node)
    sites = defaultdict(list)
    for path, info in facts.items():
        if path not in lines:
            continue
        for call in info.get("calls", []):
            if not isinstance(call, list) or len(call) not in (3, 4):
                continue
            line, reference, scope = call[:3]
            local = call[3] if len(call) == 4 else False
            if (
                type(line) is not int
                or not 1 <= line <= lines[path]
                or not _label(reference, 256)
                or type(local) is not bool
                or not isinstance(scope, list)
                or len(scope) > 64
                or not all(_label(name) for name in scope)
            ):
                continue
            qualified = ".".join([module_name(path), *scope])
            matches = declarations.get((path, qualified), ())
            if len(matches) > 1:
                matches = [n for n in matches if n.end and n.start <= line <= n.end]
            if len(matches) == 1:
                sites[matches[0].id, line].append((reference, local))
    return sites


def _reconcile_calls(batch, facts, lines, bindings):
    """A later resolution pass can add edges that conflict with local bindings."""
    sites = _call_sites(batch, facts, lines)
    nodes = {node.id: node for node in batch.nodes}
    bindings.callback_calls(sites, nodes)
    explicit = {
        (edge.source, edge.line)
        for edge in batch.edges
        if edge.kind == "calls" and edge.confidence == "explicit"
    }
    kept = []
    linked = defaultdict(set)
    for edge in batch.edges:
        key = edge.source, edge.line
        if edge.kind == "calls" and key in sites:
            calls = sites[key]
            target = nodes[edge.target]
            if target.path != nodes[edge.source].path:
                if any(
                    local and (len(calls) == 1 or target.name == reference)
                    for reference, local in calls
                ):
                    continue
                # For a single bare Python invocation the explicit import in the
                # nearest scope takes precedence over a guessed module binding.
                if (
                    len(calls) == 1
                    and calls[0][0].isidentifier()
                    and nodes[edge.source].language == "python"
                    and edge.confidence == "inferred"
                    and key in explicit
                ):
                    continue
            linked[key].add(target.name)
        kept.append(edge)
    batch.edges = kept
    for key, calls in sites.items():
        targets = linked[key]
        if len(targets) >= len(calls):
            continue
        for reference, local in calls:
            if reference.rsplit(".", 1)[-1] in targets:
                continue
            source, line = key
            reason = "local binding" if local else "unresolved"
            batch.unresolved.append(
                Unresolved(source, "calls", line, reference, reason)
            )


class GraphifyProvider:
    name = f"graphifyy@{VERSION}"

    def can_reuse(self, previous: dict[str, str], current: dict[str, str]) -> bool:
        """Keep Python ASTs only across Python edits on a fixed project layout."""
        return previous.keys() == current.keys() and all(
            path.endswith(".py") or current[path] == digest
            for path, digest in previous.items()
        )

    def __init__(self, *, timeout: float = 180, python: str = sys.executable):
        self.timeout = timeout
        self.python = python
        # Installing a grammar or switching between extras must invalidate
        # a previously complete but less capable generation.
        self.grammars = sorted(
            (dist.name, dist.version)
            for dist in importlib.metadata.distributions()
            if dist.name
            and dist.name.lower().replace("_", "-").startswith("tree-sitter")
        )

    def extract(
        self,
        sources: Sources,
        cancel: CancellationCallback | None = None,
        *,
        fragments: dict[str, bytes] | None = None,
    ) -> GraphBatch:
        raise_if_cancelled(cancel)
        with tempfile.TemporaryDirectory(prefix="firelens-graph-") as temp:
            work = Path(temp).resolve()
            root = work / "repo"
            root.mkdir()
            inputs = {}
            invalid = []
            for path, content in sorted(sources.items()):
                raise_if_cancelled(cancel)
                if not _safe_path(path):
                    raise ProviderError("Invalid structural input path")
                language = language_for(path)
                if not language or (
                    language in TEXT_ONLY and language != "configuration"
                ):
                    continue
                try:
                    content.decode("utf-8")
                except UnicodeDecodeError:
                    invalid.append(path)
                    continue
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as stream:
                    stream.write(content)
                if language != "configuration":
                    inputs[path] = test_path(path)
            if not inputs:
                return normalize({"nodes": [], "edges": [], "failed": invalid}, sources)
            if fragments is not None and any(name.endswith(".py") for name in inputs):
                with (work / "prior.jsonl").open("xb") as cache:
                    for name, row in fragments.items():
                        raise_if_cancelled(cancel)
                        if (
                            name in inputs
                            and len(row) <= MAX_ENTRY
                            and cache.tell() + len(row) <= MAX_CACHE
                        ):
                            cache.write(row)
            (work / "inputs.json").write_text(json.dumps(inputs), encoding="utf-8")
            output = self._run(root, cancel)
            raise_if_cancelled(cancel)
            if (
                not isinstance(output, dict)
                or not isinstance(output.get("versions"), dict)
                or output["versions"].get("graphifyy") != VERSION
            ):
                raise ProviderError("Unexpected Graphify version")
            if not isinstance(output.get("failed"), list):
                raise ProviderError("Invalid failed file list")
            output["failed"].extend(invalid)
            batch = normalize(output, sources)
            if fragments is not None:
                for name, *_, row in read_entries(work / "next.jsonl"):
                    raise_if_cancelled(cancel)
                    if name in inputs and name not in batch.file_issues:
                        batch.fragments[name] = row
                hits = output.get("cache_hits")
                if type(hits) is int and 0 <= hits <= len(fragments):
                    batch.cache_hits = hits
            return batch

    def _run(self, root, cancel):
        worker = Path(__file__).with_name("graphify_worker.py").resolve()
        work = root.parent
        env = {
            "HOME": str(work),
            "TMPDIR": str(work),
            "PATH": os.defpath,
            "GRAPHIFY_MAX_WORKERS": "1",
        }
        command = [self.python, "-I", "-B", str(worker), str(MAX_OUTPUT)]
        deadline = time.monotonic() + self.timeout
        with subprocess.Popen(
            command,
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as process:
            try:
                while process.poll() is None:
                    raise_if_cancelled(cancel)
                    if time.monotonic() >= deadline:
                        raise ProviderError("Graphify timed out")
                    try:
                        process.wait(timeout=0.025)
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        result = work / "result.json"
        if (
            process.returncode
            or not result.is_file()
            or result.stat().st_size > MAX_OUTPUT
        ):
            raise ProviderError("Graphify worker failed or exceeded its output limit")
        try:
            return json.loads(result.read_bytes())
        except (ValueError, RecursionError) as exc:
            raise ProviderError("Invalid Graphify response") from exc
