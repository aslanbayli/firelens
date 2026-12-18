"""Syntax support inside the isolated worker for non-generic Graphify extractors.

A grammar supplies boundaries, never a target inferred from a bare identifier.
Only declarations in the pinned provider's output need range recovery. HTML,
plain CSS and Objective-C implementations can be absent from that output.
"""

import hashlib
import re
from collections import defaultdict
from pathlib import Path

# (compiled grammar, declaration node kinds) for upstream line-only extractors.
GRAMMARS = {
    "go": ("go", "function_declaration method_declaration type_declaration"),
    "rs": ("rust", "function_item struct_item trait_item enum_item type_item"),
    "dart": ("dart", "class_definition function_signature method_signature"),
    "sh bash": ("bash", "function_definition"),
    "ps1 psm1": ("powershell", "function_statement class_statement"),
    "sql": ("sql", "create_table create_view create_function create_index"),
    "r": ("r", "binary_operator"),
    "ex exs": ("elixir", "call"),
    "jl": ("julia", "function_definition struct_definition module_definition"),
    "zig": ("zig", "function_declaration"),
    "m mm": (
        "objc",
        "class_implementation class_interface method_definition method_declaration function_definition",
    ),
    "f f90 f95 f03 f08": ("fortran", "function subroutine module program"),
    "v sv svh vh": ("verilog", "module_declaration function_declaration"),
    "tf tfvars hcl": ("hcl", "block"),
    "erl hrl escript": ("erlang", "fun_decl module_attribute"),
    "ml mli": ("ocaml", "value_definition module_definition"),
    "vb": ("vb_dotnet", "method_declaration class_block module_block"),
    "sol": ("solidity", "library_declaration contract_declaration function_definition"),
    "pas pp dpr dpk lpr": ("pascal", "defProc"),
    "html htm": ("html", "element"),
    "css": ("css", "rule_set"),
}
BY_SUFFIX = {
    "." + ext: (grammar, kinds.split())
    for extensions, (grammar, kinds) in GRAMMARS.items()
    for ext in extensions.split()
}


def _parser(grammar):
    if grammar in {"r", "erlang"}:
        try:
            from tree_sitter_language_pack import get_parser

            return get_parser(grammar)
        except (ImportError, LookupError, OSError, RuntimeError):
            return None
    from graphify.extractors.engine import _get_parser

    function = "language_ocaml" if grammar == "ocaml" else "language"
    return _get_parser("tree_sitter_" + grammar, function)[0]


def _walk(root):
    pending = [root]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed(node.named_children))


def _child(node, kind):
    return next((c for c in node.named_children if c.type == kind), None)


def _text(node):
    return node.text.decode("utf-8", "replace") if node else ""


def _span(node, name, kind, scope=()):
    first = node.start_point.row + 1
    body = node.child_by_field_name("body")
    if not body:
        body = next(
            (
                child
                for child in node.named_children
                if child.type
                in {
                    "block",
                    "do_block",
                    "compound_statement",
                    "column_definitions",
                    "script_block",
                }
            ),
            None,
        )
    last = node
    if node.type in {"function_signature", "method_signature"}:
        sibling = node.next_named_sibling
        if sibling and sibling.type == "function_body":
            last = body = sibling
    if node.type == "binary_operator":
        rhs = node.child_by_field_name("rhs")
        if rhs:
            body = rhs.child_by_field_name("body")
    end = last.end_point.row + int(bool(last.end_point.column))
    return {
        "name": name,
        "scope": list(scope),
        "kind": kind,
        "at": first,
        "start": first,
        "end": max(first, end),
        "start_byte": node.start_byte,
        "end_byte": last.end_byte,
        "signature_end": body.start_byte if body else None,
    }


def _new_node(path, name, first, kind):
    digest = hashlib.sha256(f"{path}\0{kind}\0{first}\0{name}".encode()).hexdigest()[
        :32
    ]
    return {
        "id": "syntax_" + digest,
        "label": name,
        "source_location": f"L{first}",
        "source_file": path,
        "file_type": "code",
        "_origin": "firelens.syntax",
    }


def _attribute(node):
    name = _text(_child(node, "attribute_name"))
    value = next((n for n in _walk(node) if n.type == "attribute_value"), None)
    return name, _text(value)


def _add_declarations(node, grammar, path):
    """Return syntax-proven entries for gaps in the primary extractor."""
    if grammar == "html" and node.type == "element":
        tag = _child(node, "start_tag")
        if tag:
            for child in tag.named_children:
                if child.type == "attribute":
                    key, value = _attribute(child)
                    if key == "id" and value:
                        yield _span(node, value, "element")
    elif grammar == "css" and node.type == "rule_set":
        selectors = _child(node, "selectors")
        if selectors:
            for part in _walk(selectors):
                if part.type in {"class_name", "id_name"}:
                    yield _span(node, _text(part), "selector")
    elif grammar == "objc" and node.type == "class_implementation":
        owner = _text(_child(node, "identifier"))
        if owner:
            yield _span(node, owner, "class")
    elif grammar == "objc" and node.type == "method_definition":
        cls = node.parent
        while cls and cls.type != "class_implementation":
            cls = cls.parent
        name = _text(_child(node, "identifier"))
        if name and cls:
            owner = _text(_child(cls, "identifier"))
            yield _span(node, name, "function", (owner,))
    elif grammar == "objc" and node.type == "function_definition":
        declarator = node.child_by_field_name("declarator")
        if declarator:
            name = _text(declarator.child_by_field_name("declarator"))
            if name:
                yield _span(node, name, "function")


def _simple_name(label):
    return re.sub(
        r"/\d+$", "", label.removesuffix("()").lstrip("+-.").rsplit(".", 1)[-1]
    )


def _at_line(records):
    by_line = defaultdict(list)
    for item in records:
        match = re.fullmatch(r"L(\d+)", item.get("source_location") or "")
        if match:
            by_line[int(match[1])].append(item)
    return by_line


def _ranges(root, grammar, kinds, records, path, source, nodes):
    spans = []
    by_line = _at_line(records)
    known = set()
    lines = source.decode("utf-8", "replace").split("\n")
    for node in _walk(root):
        if node.type not in kinds:
            continue
        if grammar == "r":
            rhs = node.child_by_field_name("rhs")
            if not rhs or rhs.type != "function_definition":
                continue
        if grammar == "elixir" and _text(node.child_by_field_name("target")) not in {
            "def",
            "defp",
            "defmodule",
            "defmacro",
            "defprotocol",
            "defimpl",
        }:
            continue
        line = node.start_point.row + 1
        for raw in by_line.get(line, []):
            label = raw["label"].removeprefix(".").removesuffix("()")
            if label == Path(path).name or label.endswith(" script"):
                continue
            name = _simple_name(label)
            if not name or not re.search(
                r"(?<!\w)" + re.escape(name) + r"(?!\w)", lines[line - 1]
            ):
                continue
            if (name, line) in known:
                continue
            kind = "class" if raw.get("_callable_class") else "function"
            if grammar in {"sql", "hcl", "verilog"}:
                kind = "symbol"
            spans.append(_span(node, label, kind))
            known.add((name, line))
        for span in _add_declarations(node, grammar, path):
            key = span["name"], line
            if key not in known:
                nodes.append(_new_node(path, span["name"], line, span["kind"]))
                spans.append(span)
                known.add(key)
    return spans


def supplement(paths, root, raw, facts):
    """Use a targeted syntax tree only when no generic tree was handed back."""
    by_file = defaultdict(list)
    for item in raw["nodes"]:
        by_file[item.get("source_file")].append(item)
    for file in paths:
        path = file.relative_to(root).as_posix()
        if path in facts:
            continue
        spec = BY_SUFFIX.get(file.suffix.casefold())
        if not spec:
            continue
        grammar, kinds = spec
        parser = _parser(grammar)
        if not parser:
            facts[path] = {"missing_grammar": True}
            continue
        source = file.read_bytes()
        tree = parser.parse(source)
        records = by_file[path]
        file_node = next((n for n in records if n["label"] == file.name), None)
        if file_node is None:
            file_node = _new_node(path, file.name, 1, "file")
            raw["nodes"].append(file_node)
        elif not file_node.get("source_location"):
            file_node["source_location"] = "L1"
        spans = _ranges(
            tree.root_node, grammar, kinds, records, path, source, raw["nodes"]
        )
        facts[path] = {
            "spans": spans,
            "parse_error": tree.root_node.has_error,
            "syntax": grammar,
        }
