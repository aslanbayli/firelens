"""Bounded lexical blocks for FTS. The original bytes are stored once per file."""

import re
from collections.abc import Iterator

IDENTIFIER = re.compile(r"[^\W_]+")
CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def components(text: str) -> Iterator[str]:
    """Preserve order and repetitions when checking neighboring words."""
    for word in IDENTIFIER.finditer(text):
        for part in CAMEL_BOUNDARY.split(word[0][:128]):
            yield part.casefold()


def name_parts(text: str, limit: int = 32) -> tuple[str, ...]:
    """Return each distinct component once for indexing and coverage."""
    parts = {}
    for part in components(text):
        parts[part] = None
        if len(parts) == limit:
            break
    return tuple(parts)


def terms(text: str, limit: int = 32) -> tuple[str, ...]:
    parts = {}
    for match in IDENTIFIER.finditer(text):
        word = match[0]
        for part in [word, *CAMEL_BOUNDARY.split(word[:128])]:
            parts[part[:128].casefold()] = None
            if len(parts) >= limit:
                return tuple(parts)
    return tuple(parts)


def lexical_blocks(content: bytes) -> Iterator[tuple[int, int, str]]:
    """Index source windows, preserving Markdown and reStructuredText headings."""
    lines = content.decode("utf-8", "replace").split("\n")
    start = 0
    length = 0
    for index, line in enumerate(lines):
        heading = line.startswith("#") or (
            index + 1 < len(lines) and re.fullmatch(r"[=\-~^]{3,}\s*", lines[index + 1])
        )
        if index > start and (
            index - start >= 48 or length + len(line) > 4096 or heading
        ):
            block = "\n".join(lines[start:index])
            if block.strip():
                yield start + 1, index, block
            start, length = index, 0
        length += len(line) + 1
    if lines and not lines[-1]:
        lines.pop()
    block = "\n".join(lines[start:])
    if block.strip():
        yield start + 1, len(lines), block
