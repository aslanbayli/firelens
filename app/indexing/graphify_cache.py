"""Transport a bounded subset of Graphify's versioned Python AST cache.

This trusted sibling loads under isolated mode in the worker. Only portable
per-file entries and the ranges from the same parse survive a job. The
upstream extractor always resolves the complete current project together.
"""

import json
import re
from pathlib import Path

MAX_ENTRY = 512 * 1024
MAX_CACHE = 16 * 1024 * 1024


def read_entries(path: Path):
    if not path.is_file() or path.stat().st_size > MAX_CACHE:
        return
    with path.open("rb") as stream:
        for row in stream:
            if len(row) > MAX_ENTRY:
                continue
            try:
                name, namespace, key, ast, facts = json.loads(row)
                if (
                    isinstance(name, str)
                    and name.endswith(".py")
                    and isinstance(namespace, str)
                    and isinstance(key, str)
                    and re.fullmatch("[a-f0-9]{64}", key)
                    and isinstance(ast, str)
                    and isinstance(facts, dict)
                    and isinstance(facts.get("spans"), list)
                    and isinstance(facts.get("calls"), list)
                    and not facts.get("parse_error")
                ):
                    yield name, namespace, key, ast, facts, row
            except (ValueError, TypeError, RecursionError):
                continue


class PythonCache:
    def __init__(self, root, inputs, facts):
        from graphify.cache import cache_dir

        self.root = root
        self.directory = cache_dir(root.parent, kind="ast")
        self.restored = {}
        for name, namespace, key, ast, info, row in read_entries(
            root.parent / "prior.jsonl"
        ):
            if name not in inputs or namespace != self.directory.name:
                continue
            try:
                # Bind both the graph and ranges to Graphify's current key.
                if self._key(name) != key:
                    continue
                payload = json.loads(ast)
                if not isinstance(payload, dict) or not all(
                    isinstance(payload.get(field), list) for field in ("nodes", "edges")
                ):
                    continue
                with (self.directory / f"{key}.json").open(
                    "x", encoding="utf-8"
                ) as entry:
                    entry.write(ast)
            except (OSError, ValueError, RecursionError):
                continue
            facts[name] = info
            self.restored[name] = (info, row)

    def _key(self, name):
        from graphify.cache import file_hash
        from graphify.extract import cache_salt

        path = self.root / name
        if cache_salt(path):
            return None
        return file_hash(
            path, self.root, cache_root=self.root.parent, include_frontmatter=True
        )

    def _entry(self, name, info):
        key = self._key(name)
        if key is None:
            return None
        entry = self.directory / f"{key}.json"
        if not entry.is_file() or entry.stat().st_size > MAX_ENTRY:
            return None
        ast = entry.read_text(encoding="utf-8")
        values = [name, self.directory.name, key, ast, info]
        return json.dumps(values, separators=(",", ":")).encode() + b"\n"

    def save(self, facts):
        hits = 0
        with (self.root.parent / "next.jsonl").open("xb") as stream:
            for name, info in sorted(facts.items()):
                if not name.endswith(".py") or info.get("parse_error"):
                    continue
                old = self.restored.get(name)
                if old and old[0] is info:
                    hits += 1
                    row = old[1]
                else:
                    try:
                        row = self._entry(name, info)
                    except (ValueError, OSError):
                        continue
                if (
                    not row
                    or len(row) > MAX_ENTRY
                    or stream.tell() + len(row) > MAX_CACHE
                ):
                    continue
                stream.write(row)
        return hits
