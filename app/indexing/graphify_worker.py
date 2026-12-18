"""Private single-job process for the pinned Graphify structural pipeline.

Executed by filename under Python isolated mode. The only project files in this
process's working directory are the bytes staged by the parent.
"""

import importlib.metadata
import json
import os
import sys
from pathlib import Path


def restrict_io(work: Path) -> None:
    """Prevent Python resolver side reads, network requests and helper commands."""
    libraries = [Path(path).resolve() for path in sys.path if path]
    libraries.append(Path(sys.base_prefix).resolve())

    def check(event, args):
        if event in {
            "socket.connect",
            "socket.getaddrinfo",
            "socket.bind",
            "subprocess.Popen",
            "os.system",
            "os.exec",
            "os.posix_spawn",
        }:
            raise PermissionError("External services are disabled")
        if event != "open" or isinstance(args[0], int):
            return
        path = Path(os.fsdecode(args[0])).resolve()
        if path.name in {".env", ".env.local"}:
            raise PermissionError("Credentials are outside the extraction scope")
        if path.is_relative_to(work) or path == Path(os.devnull):
            return
        if not args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
            if any(path.is_relative_to(lib) for lib in libraries):
                return
        raise PermissionError("Outside the extraction scope")

    sys.addaudithook(check)


def local_binding(node, name, language, source, cache):
    """Check bare calls against the pinned extractor's lexical scope rules."""
    from graphify.extractors import engine

    if not name.isidentifier():
        return False
    if language in {"tree_sitter_javascript", "tree_sitter_typescript"}:
        scope = engine._js_receiver_binding_scope(node, name, source, cache)
        return scope is not None and scope.type != "program"
    if language == "tree_sitter_python":
        current = node.parent
        while current:
            if current.type in {"function_definition", "lambda"}:
                if current not in cache:
                    cache[current] = engine._python_local_bound_names(
                        current, source, comprehension_targets=False
                    ) - engine._python_global_names(current, source)
                if name in cache[current]:
                    return True
            current = current.parent
    return False


def java_test(node):
    """Read JUnit annotations, including a disabled enclosing test class."""
    if node.type != "method_declaration":
        return False
    active = None
    current = node
    while current:
        if current.type in {"method_declaration", "class_declaration"}:
            modifiers = next(
                (n for n in current.named_children if n.type == "modifiers"), None
            )
            for annotation in modifiers.named_children if modifiers else ():
                if annotation.type not in {"annotation", "marker_annotation"}:
                    continue
                name = annotation.child_by_field_name("name")
                if not name:
                    continue
                label = name.text
                if b"." in label and not label.startswith(b"org.junit."):
                    continue
                short = label.rsplit(b".", 1)[-1]
                if short in {b"Disabled", b"Ignore"}:
                    return False
                if current == node and short in {
                    b"Test",
                    b"ParameterizedTest",
                    b"RepeatedTest",
                    b"TestFactory",
                    b"TestTemplate",
                }:
                    active = True
        current = current.parent
    return active


def tree_facts(tree, source, config, upstream, tests=None):
    """Collect ranges and unresolved call sites from the same syntax tree."""
    spans = []
    calls = []
    bindings = {}
    pending = [(tree.root_node, ())]
    while pending:
        node, scope = pending.pop()
        kind = None
        name = None
        declaration = node
        callable_value = None
        callback = None
        if tests and node.type in {"arrow_function", "function_expression"}:
            callback = tests.callback(node, source, bindings)
        if callback:
            name, declaration, enabled = callback
            kind = "function"
            callable_value = node
        elif node.type in config.class_types:
            kind = "class"
        elif node.type in config.function_types or node.type == "function_signature":
            kind = "function"
        elif node.type == "variable_declarator":
            value = node.child_by_field_name("value")
            if value and value.type in {"arrow_function", "function_expression"}:
                kind = "function"
                declaration = node.parent
                callable_value = value
        elif node.type == "assignment_expression":
            left = node.child_by_field_name("left")
            value = node.child_by_field_name("right")
            if (
                left
                and left.type == "member_expression"
                and value
                and value.type in {"arrow_function", "function_expression"}
                and left.text.startswith((b"exports.", b"module.exports."))
            ):
                prop = left.child_by_field_name("property")
                if prop:
                    name = prop.text.decode("utf-8", "replace")
                    kind = "function"
                    callable_value = value
        if kind and not name:
            if config.resolve_function_name_fn and kind == "function":
                name = config.resolve_function_name_fn(node, source)
            else:
                name = upstream._resolve_name(node, source, config)
        if name:
            if declaration.parent and declaration.parent.type in {
                "decorated_definition",
                "export_statement",
            }:
                declaration = declaration.parent
            body = node.child_by_field_name(config.body_field)
            if callable_value:
                body = callable_value.child_by_field_name("body")
            first = declaration.start_point.row + 1
            last = declaration.end_point.row + (
                1 if declaration.end_point.column else 0
            )
            spans.append(
                {
                    "name": name,
                    "scope": list(scope),
                    "kind": kind,
                    "at": node.start_point.row + 1,
                    "start": first,
                    "end": last,
                    "start_byte": declaration.start_byte,
                    "end_byte": declaration.end_byte,
                    "signature_end": body.start_byte if body else None,
                }
            )
            if config.ts_module == "tree_sitter_java":
                spans[-1]["test"] = java_test(node)
            if callback:
                spans[-1].update(callback=True, test=enabled)
            scope = (*scope, name)
        if node.type in config.call_types:
            function = node.child_by_field_name(config.call_function_field)
            if function and function.end_byte - function.start_byte <= 256:
                reference = source[function.start_byte : function.end_byte].decode(
                    "utf-8", "replace"
                )
                local = local_binding(
                    node, reference, config.ts_module, source, bindings
                )
                calls.append([node.start_point.row + 1, reference, list(scope), local])
        pending.extend((child, scope) for child in reversed(node.named_children))
    info = {"spans": spans, "calls": calls, "parse_error": tree.root_node.has_error}
    if tests:
        info["named_imports"] = tests.imports
    return info


def capture_ranges(
    upstream, root: Path, facts: dict, inputs, link_facts, web_tests
) -> None:
    """Use the pinned generic extractor's tree argument to avoid a second parse."""
    from graphify.extractors.engine import _get_parser

    original = upstream._extract_generic

    def with_ranges(path, config, **options):
        parser, error = _get_parser(config.ts_module, config.ts_language_fn)
        if error:
            return original(path, config, **options)
        original_bytes = path.read_bytes()
        source = options.get("source_override")
        if source is None:
            source = original_bytes
        if config.ts_module == "tree_sitter_cpp":
            source = source.replace(b"\r\n", b"\n")
        if source and not source.endswith(b"\n"):
            source += b"\n"
            options["source_override"] = source
        tree = options.get("tree") or parser.parse(source)
        options["tree"] = tree
        result = original(path, config, **options)
        relative = path.resolve().relative_to(root).as_posix()
        tests = None
        if inputs.get(relative) and config.ts_module in {
            "tree_sitter_javascript",
            "tree_sitter_typescript",
        }:
            tests = web_tests(tree.root_node)
        info = tree_facts(tree, source, config, upstream, tests)
        info.update(
            link_facts(tree.root_node, config.ts_module.removeprefix("tree_sitter_"))
        )
        if source != original_bytes:
            restore_offsets(info, source, original_bytes)
        facts[relative] = info
        return result

    # Graphify's public extract returns locations only. This single pinned
    # hook lives and dies in this worker, never in a warm client process.
    upstream._extract_generic = with_ranges


def restore_offsets(info, parsed: bytes, original: bytes):
    """Undo CRLF normalization and line-preserving masks in embedded scripts."""
    from bisect import bisect_right

    def starts(data):
        return [0] + [i + 1 for i, char in enumerate(data) if char == 10]

    parsed_lines = starts(parsed)
    lines = starts(original)
    for span in info["spans"]:
        for field in ("start_byte", "end_byte", "signature_end"):
            offset = span[field]
            if offset is None:
                continue
            row = bisect_right(parsed_lines, offset) - 1
            span[field] = (
                min(len(original), lines[row] + offset - parsed_lines[row])
                if row < len(lines)
                else len(original)
            )


def main():
    root = Path.cwd().resolve()
    work = root.parent
    # Isolated mode has no working directory or project on sys.path. Import
    # this trusted sibling, then remove the directory before loading Graphify.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from graphify_cache import PythonCache
    from graphify_syntax import link_facts, supplement
    from graphify_web import WebTests

    sys.path.pop(0)
    restrict_io(work)
    import graphify.extract as upstream
    from graphify.build import build_from_json

    inputs = json.loads((work / "inputs.json").read_bytes())
    paths = [root / name for name in inputs]
    facts = {}
    cache = (
        PythonCache(root, inputs, facts) if (work / "prior.jsonl").is_file() else None
    )
    capture_ranges(upstream, root, facts, inputs, link_facts, WebTests)
    supported = [p for p in paths if p.suffix.casefold() not in {".html", ".htm"}]
    raw = (
        upstream.extract(supported, root=root, cache_root=work, parallel=False)
        if supported
        else {"nodes": [], "edges": []}
    )
    supplement(paths, root, raw, facts)
    # Assembly can coalesce parallel relations. Preserve extraction before
    # passing copies into Graphify's mutating directed assembler.
    nodes = raw["nodes"]
    edges = raw["edges"]
    graph = build_from_json(
        {
            "nodes": [dict(node) for node in nodes],
            "edges": [dict(edge) for edge in edges],
        },
        directed=True,
        root=root,
        dedup=False,
    )
    seen = {(e["source"], e["target"], e.get("relation")) for e in edges}
    for source, target, attrs in graph.edges(data=True):
        if (source, target, attrs.get("relation")) not in seen:
            edges.append(dict(attrs, source=source, target=target))
    versions = {
        dist.name: dist.version
        for dist in importlib.metadata.distributions()
        if dist.name.lower().replace("_", "-").startswith(("graphifyy", "tree-sitter"))
    }
    failed = []
    for name in raw.get("failed_sources", []) + raw.get("skipped_sources", []):
        if isinstance(name, str) and Path(name).resolve().is_relative_to(root):
            relative = Path(name).resolve().relative_to(root).as_posix()
            if facts.get(relative, {}).get("syntax") != "css":
                failed.append(relative)
    result = {
        "nodes": nodes,
        "edges": edges,
        "facts": facts,
        "versions": versions,
        "failed": failed,
        "cache_hits": cache.save(facts) if cache else 0,
    }
    with (work / "result.json").open("xb") as output:
        for chunk in json.JSONEncoder(separators=(",", ":")).iterencode(result):
            output.write(chunk.encode())
            if output.tell() > int(sys.argv[1]):
                raise ValueError("Graph output exceeds the configured bound")


if __name__ == "__main__":
    main()
