"""Worker-only syntax for anonymous JS and TS test callbacks."""

RUNNERS = {"it", "it.only", "it.skip", "xit", "test", "test.only", "test.skip", "xtest"}
FRAMEWORKS = {"@jest/globals", "@playwright/test", "vitest", "mocha", "node:test"}


def _callee(node):
    if node and node.type == "call_expression":
        name = node.child_by_field_name("function")
        if name and name.end_byte - name.start_byte < 40:
            return name.text.decode("utf-8", "replace")
    return ""


def _skipped_suite(node):
    parent = node.parent
    while parent:
        if _callee(parent) in {"describe.skip", "xdescribe", "test.describe.skip"}:
            return True
        parent = parent.parent
    return False


class WebTests:
    def __init__(self, root):
        self.imports = []
        self.custom = set()
        for statement in root.named_children:
            if statement.type == "import_statement":
                self._imports(statement)

    def _imports(self, statement):
        path = statement.child_by_field_name("source")
        if not path or any(n.type == "type" for n in statement.children):
            return
        module = path.text[1:-1].decode("utf-8", "replace")
        line = statement.start_point.row + 1
        for clause in statement.named_children:
            if clause.type != "import_clause":
                continue
            for item in clause.named_children:
                if item.type == "identifier":
                    self.custom.add(item.text.decode("utf-8", "replace"))
                elif item.type == "named_imports":
                    for specifier in item.named_children:
                        self._binding(specifier, module, line)

    def _binding(self, specifier, module, line):
        name = specifier.child_by_field_name("name")
        if not name or any(n.type == "type" for n in specifier.children):
            return
        alias = specifier.child_by_field_name("alias") or name
        original = name.text.decode("utf-8", "replace")
        local = alias.text.decode("utf-8", "replace")
        if module not in FRAMEWORKS or original != local:
            self.custom.add(local)
        if module.startswith(("./", "../")):
            self.imports.append([line, original, local])

    def callback(self, node, source, bindings):
        """Use the literal test title and the enclosing invocation as its range."""
        from graphify.extractors.engine import _js_receiver_binding_scope

        args = node.parent
        if not args or args.type != "arguments" or args.named_child(1) != node:
            return None
        call = args.parent
        runner = _callee(call)
        title = args.named_child(0)
        if runner not in RUNNERS or not title or title.type != "string":
            return None
        name = runner.partition(".")[0]
        if name in self.custom or _js_receiver_binding_scope(
            call, name, source, bindings
        ):
            return None
        if title.end_byte - title.start_byte > 128:
            return None
        label = title.text.decode("utf-8", "replace")
        if not label.isprintable():
            return None
        enabled = runner in {
            "it",
            "it.only",
            "test",
            "test.only",
        } and not _skipped_suite(call)
        return f"{runner}({label})", call, enabled
