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
    "pas pp dpr dpk lpr": ("pascal", "defProc unit program"),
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


def _walk(root, *, skip_scopes=()):
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type in skip_scopes:
            continue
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


def _rust_attributes(node, span):
    """Rust attributes are siblings of a function, including in inline test modules."""
    previous = node.prev_named_sibling
    names = set()
    while previous:
        if previous.type == "attribute_item":
            attr = _child(previous, "attribute")
            if attr and attr.named_children:
                names.add(_text(attr.named_children[0]))
                span["start"] = previous.start_point.row + 1
                span["start_byte"] = previous.start_byte
        elif previous.type not in {"line_comment", "block_comment"}:
            break
        previous = previous.prev_named_sibling
    if "ignore" in names:
        span["test"] = False
    elif names & {"test", "tokio::test", "async_std::test", "actix_web::test"}:
        span["test"] = True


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
            if grammar == "pascal" and node.type in {"program", "unit"}:
                kind = "symbol"
            if grammar == "vb_dotnet" and node.type in {"class_block", "module_block"}:
                kind = "class"
            scope = ()
            if grammar == "go" and node.type == "method_declaration":
                # The owner can live in a different file, or share an upstream
                # ID with store.go. Go declares it directly on the method.
                receiver = node.child_by_field_name("receiver")
                if receiver:
                    owner = next(
                        (n for n in _walk(receiver) if n.type == "type_identifier"),
                        None,
                    )
                    if owner:
                        scope = (_text(owner),)
            span = _span(node, label, kind, scope)
            if grammar == "rust" and node.type == "function_item":
                _rust_attributes(node, span)
            spans.append(span)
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
    by_id = {}
    for item in raw["nodes"]:
        by_file[item.get("source_file")].append(item)
        if item.get("id"):
            by_id[item["id"]] = item
    # Native source/header pairs can retain both containment edges while
    # Graphify merges their same-name function nodes. Recover a second
    # definition only if its own syntax tree confirms it. The shared provider
    # ID then prevents an incoming call from picking either body arbitrarily.
    for edge in raw["edges"]:
        path = edge.get("source_file")
        if edge.get("relation") != "contains" or path not in facts:
            continue
        owner = by_id.get(edge.get("source"))
        target = by_id.get(edge.get("target"))
        if not owner or owner.get("source_file") != path or not target:
            continue
        other = target.get("source_file")
        if other in facts and other != path and target.get("file_type") == "code":
            by_file[path].append(dict(target, source_location=None))
    for file in paths:
        path = file.relative_to(root).as_posix()
        if path in facts:
            preserve_collisions(
                path, by_file[path], facts[path].get("spans", []), raw["nodes"]
            )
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
            **link_facts(tree.root_node, grammar),
        }


def preserve_collisions(path, records, spans, nodes):
    """Keep coalesced overloads visible and their shared endpoint ambiguous."""
    by_name = defaultdict(list)
    for record in records:
        label = record.get("label")
        if isinstance(label, str):
            by_name[label.removeprefix(".").removesuffix("()")].append(record)
    for span in spans:
        if span.get("callback"):
            nodes.append(_new_node(path, span["name"], span["start"], "function"))
            continue
        candidates = by_name.get(span["name"], ())
        if not candidates or any(
            record.get("source_location") in {f"L{span['at']}", f"L{span['start']}"}
            for record in candidates
        ):
            continue
        # An upstream identifier reused by two declarations cannot be the
        # sole proof of either incoming edge. Retain it for disambiguation.
        nodes.append(
            dict(candidates[0], source_file=path, source_location=f"L{span['at']}")
        )


def _pascal_links(root):
    """Limit unqualified calls to one explicit unit and its public interface."""
    unit = _child(root, "unit")
    if unit:
        module = _text(_child(unit, "moduleName"))
        public = _child(unit, "interface")
        if not module or not public:
            return {}
        names = {
            _text(node.child_by_field_name("name")).casefold()
            for node in public.named_children
            if node.type == "declProc"
        }
        exports = []
        for node in _walk(unit):
            if node.type == "defProc" and node.parent.type == "implementation":
                header = node.child_by_field_name("header")
                name = _text(header.child_by_field_name("name")) if header else ""
                if name and name.casefold() in names:
                    exports.append([node.start_point.row + 1, module + "." + name])
        return {"exports": exports}
    program = _child(root, "program")
    if not program:
        return {}
    units = [
        _text(name)
        for decl in program.named_children
        if decl.type == "declUses"
        for name in decl.named_children
        if name.type == "moduleName"
    ]
    if len(units) != 1:
        return {}
    hidden = set()
    calls = []
    for node in _walk(program):
        if node.type.startswith("decl"):
            hidden.add(_text(node.child_by_field_name("name")).casefold())
        if node.type == "exprCall":
            target = node.child_by_field_name("entity")
            if target and target.type == "identifier":
                calls.append((node.start_point.row + 1, _text(target)))
    return {
        "uses": [
            [line, units[0] + "." + name]
            for line, name in calls
            if name.casefold() not in hidden
        ]
    }


def _vb_links(root):
    """Recognize simple module-qualified calls without substituting an instance."""
    hidden = set()
    exports = []
    calls = []
    for node in _walk(root):
        line = node.start_point.row + 1
        if node.type == "namespace_block":
            return {}
        if node.type in {"variable_declarator", "parameter", "class_block"}:
            hidden.add(_text(node.child_by_field_name("name")).casefold())
        elif node.type == "method_declaration" and node.parent.type == "module_block":
            module = _text(node.parent.child_by_field_name("name"))
            name = _text(node.child_by_field_name("name"))
            modifiers = _text(node.child_by_field_name("modifiers")).casefold()
            if module and name and "private" not in modifiers:
                exports.append([line, module + "." + name])
        elif node.type == "invocation":
            target = node.child_by_field_name("target")
            if target and target.type == "member_access":
                module = _text(target.child_by_field_name("object"))
                member = _text(target.child_by_field_name("member"))
                if module.isidentifier() and member.isidentifier():
                    calls.append((line, module, member))
    return {
        "exports": exports,
        "uses": [
            [line, owner + "." + name]
            for line, owner, name in calls
            if owner.casefold() not in hidden
        ],
    }


def _fortran_links(root):
    """An ordinary array subscript has the same syntax as an external call."""
    exports = []
    calls = []
    for block in root.named_children:
        if block.type == "function":
            header = _child(block, "function_statement")
            name = _text(header.child_by_field_name("name")) if header else ""
            if name:
                exports.append([block.start_point.row + 1, "external." + name])
        if block.type != "program":
            continue
        external = set()
        for node in block.named_children:
            if node.type != "variable_declaration":
                continue
            if any(
                _text(attr).casefold() == "external"
                for attr in node.children_by_field_name("attribute")
            ):
                external.update(
                    _text(d).casefold()
                    for d in node.children_by_field_name("declarator")
                    if d.type == "identifier"
                )
        # A nested scope may redeclare the name as an array or a local procedure.
        scopes = ("block_construct", "internal_procedures", "associate_statement")
        for node in _walk(block, skip_scopes=scopes):
            if node.type == "call_expression":
                name = _text(_child(node, "identifier"))
                if name.casefold() in external:
                    calls.append([node.start_point.row + 1, "external." + name])
    return {"exports": exports, "uses": calls}


def link_facts(root, grammar):
    """Read explicit local imports and qualified syntax where upstream lost a link."""
    if grammar == "pascal":
        return _pascal_links(root)
    if grammar == "vb_dotnet":
        return _vb_links(root)
    if grammar == "fortran":
        return _fortran_links(root)
    if grammar not in {
        "html",
        "css",
        "zig",
        "dart",
        "julia",
        "cpp",
        "scala",
        "objc",
        "java",
        "kotlin",
    }:
        return {}
    bindings = []
    calls = []
    exports = []
    package = ""
    excluded = set()
    for node in _walk(root):
        kind = node.type
        line = node.start_point.row + 1
        if grammar == "html" and kind == "attribute":
            key, value = _attribute(node)
            if key in {"src", "href"} and value:
                bindings.append([line, value, ""])
        elif grammar == "css" and kind == "import_statement":
            value = _child(node, "string_value")
            if value:
                bindings.append([line, _text(value).strip("'\""), ""])
        elif grammar == "zig":
            if kind == "variable_declaration":
                match = re.fullmatch(
                    r'\s*const\s+(\w+)\s*=\s*@import\("([^"]+)"\)\s*;', _text(node)
                )
                if match:
                    bindings.append([line, match[2], match[1]])
            if kind == "call_expression":
                target = node.child_by_field_name("function")
                if target and target.type == "field_expression":
                    calls.append([line, _text(target)])
        elif grammar == "julia" and kind == "call_expression":
            if node.parent.type == "signature":
                continue
            name = _text(node.named_children[0]) if node.named_child_count else ""
            if name == "include" and node.parent.type == "source_file":
                match = re.fullmatch(r'include\("([^"]+)"\)', _text(node))
                if match:
                    bindings.append([line, match[1], ""])
            elif name.isidentifier():
                calls.append([line, name])
        elif grammar == "dart":
            if kind == "import_or_export":
                match = re.fullmatch(r"""import\s+['"]([^'"]+)['"]\s*;""", _text(node))
                if match:
                    bindings.append([line, match[1], ""])
            if kind == "selector" and _child(node, "argument_part"):
                name = node.prev_named_sibling
                if name and name.type == "identifier":
                    calls.append([line, _text(name)])
        elif grammar in {"objc", "cpp"}:
            if kind == "preproc_include":
                header = _text(node.child_by_field_name("path"))
                if header.startswith('"') and header.endswith('"'):
                    bindings.append([line, header[1:-1], ""])
            elif grammar == "objc" and kind == "message_expression":
                receiver = _text(node.child_by_field_name("receiver"))
                method = _text(node.child_by_field_name("method"))
                if (
                    receiver[:1].isupper()
                    and method
                    and len(node.children_by_field_name("method")) == 1
                ):
                    calls.append([line, receiver + "." + method])
            elif grammar == "cpp" and kind == "call_expression":
                target = node.child_by_field_name("function")
                if target and target.type == "qualified_identifier":
                    calls.append([line, _text(target)])
            elif grammar == "cpp" and kind == "function_declarator":
                name = _text(node.child_by_field_name("declarator"))
                current = node.parent
                while current:
                    if current.type == "namespace_definition":
                        name = _text(current.child_by_field_name("name")) + "::" + name
                    current = current.parent
                if "::" in name:
                    exports.append([line, name])
        elif grammar in {"scala", "java", "kotlin"}:
            if kind in {"package_clause", "package_declaration", "package_header"}:
                package = _text(node).removeprefix("package").strip().removesuffix(";")
            elif grammar == "scala" and kind == "import_declaration":
                bindings.append([line, _text(node).removeprefix("import").strip(), ""])
            elif grammar == "scala" and kind == "call_expression":
                target = node.child_by_field_name("function")
                if target and target.type == "field_expression":
                    calls.append([line, _text(target)])
        if kind in {
            "formal_parameter",
            "parameter",
            "parameter_declaration",
            "val_definition",
            "var_definition",
            "initialized_variable_definition",
            "assignment",
        }:
            name = (
                node.child_by_field_name("name")
                or node.child_by_field_name("pattern")
                or _child(node, "identifier")
            )
            if name:
                excluded.add(_text(name))
    return {
        "package": package,
        "bindings": bindings,
        "exports": exports,
        "uses": [
            [line, key] for line, key in calls if key.partition(".")[0] not in excluded
        ],
    }
