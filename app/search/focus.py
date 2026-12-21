"""Bounded textual hints within one authorized declaration, never graph edges."""

import re

from app.core.context import Expansion
from app.indexing.graph_provider import Declaration

# Ignore delimiters inside ordinary quoted strings and trailing comments.
NON_CODE = re.compile(r"""'[^'\n]*'|"[^"\n]*"|`[^`\n]*`|#.*|//.*""")
MARKERS = {
    "enclosing_condition": re.compile(
        r"^(?:}\s*)?(?:if|elif|else|unless|while|for|guard|when|case)\b"
    ),
    "call_arguments": re.compile(
        r"\b(?!(?:if|while|for|switch|catch|return|assert)\b)\w+\s*\("
    ),
    "return_value": re.compile(r"\b(?:return|yield)\b"),
    "error_handling": re.compile(r"\b(?:raise|throw|except|catch|finally|panic)\b"),
    "test_assertions": re.compile(r"\b(?:assert\w*|expect|raises)\b"),
}


def statement(lines: list[str], start: int, end: int) -> range:
    """Keep a short multiline expression together, stopping before a new body."""
    depth = 0
    for n in range(start, min(end, start + 11) + 1):
        text = NON_CODE.sub("", lines[n - 1]).rstrip()
        depth += sum(text.count(c) for c in "([{") - sum(text.count(c) for c in ")]}")
        if depth <= 0 or (depth == 1 and text.endswith(") {")):
            return range(start, n + 1)
    return range(start, start + 1)


def focused_lines(
    lines: list[str], node: Declaration, kind: Expansion, focus: int | None
) -> tuple[int, ...]:
    """Select the nearest matching statements. A missing hint proves no absence."""
    if not node.end:
        return ()
    marker = MARKERS[kind]
    at = focus or node.start
    first = max(node.start, at - 100)
    last = min(node.end, at + 100)
    if kind == "enclosing_condition" and focus:
        # A preceding sibling branch is not an enclosing condition.
        indent = len(lines[at - 1]) - len(lines[at - 1].lstrip()) + 1
        for n in range(at, first - 1, -1):
            text = NON_CODE.sub("", lines[n - 1]).rstrip()
            width = len(text) - len(text.lstrip())
            if not text.strip(" \t)]:{") or width >= indent:
                continue
            if marker.match(text.lstrip()):
                return tuple(statement(lines, n, node.end))
            indent = width
        return ()

    matches = []
    window = list(range(first, last + 1))
    if kind == "test_assertions" or (
        not focus and kind in {"return_value", "error_handling"}
    ):
        # The final outcome often follows a long run of setup or validation.
        window.extend(range(max(last + 1, node.end - 20), node.end + 1))
    for n in window:
        text = NON_CODE.sub("", lines[n - 1]).strip()
        if not marker.search(text):
            continue
        if kind == "call_arguments":
            if re.match(r"(?:async )?(?:def|class|function)\b", text):
                continue
            call = statement(lines, n, node.end)
            if not focus or focus in call:
                return tuple(call)
            continue
        matches.append(n)
    if focus and kind == "test_assertions":
        # Prefer the first check on the result and the final expectation.
        # A preceding assertion may only be setup. Keep it as a fallback
        # for patterns like "with pytest.raises(...)" around the call.
        checks = [n for n in matches if n >= focus]
        matches = [checks[0], checks[-1]] if checks else matches[-1:]
    elif focus:
        matches.sort(key=lambda n: (abs(n - focus), n < focus))
    elif len(matches) > 2:
        matches = [matches[0], matches[-1]]
    numbers = set()
    for n in matches[:2]:
        numbers.update(statement(lines, n, node.end))
    return tuple(sorted(numbers))
