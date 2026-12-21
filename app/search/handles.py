"""Scope-bound navigation handles. Every reopen still requires an authorized reader."""

import base64
import hashlib
import re

from app.core.context import ContextRequest
from app.indexing.graph_provider import Declaration
from app.search.candidates import block
from app.storage.database import IndexReader


def digest(text: str, length: int = 10) -> str:
    return (
        base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()[:length])
        .decode()
        .rstrip("=")
    )


class Navigation:
    def __init__(
        self,
        reader: IndexReader,
        request: ContextRequest,
        view: str = "",
        revision: str = "",
    ):
        self.reader = reader
        self.view = view
        self.label = {"S": "staged", "W": "worktree", "U": "worktree + untracked"}.get(
            view, "HEAD" if view else ""
        )
        meta = reader.metadata
        self.scope = meta["root"] + "\0" + meta["policy"]
        if view:
            self.scope += "\0" + view + "\0" + revision + "\0" + meta["digest"]
        query = request.model_dump_json(exclude={"repository", "cursor"})
        self.page_scope = self.scope + "\0" + meta["generation"] + "\0" + query

    def reference(self, node: Declaration, focus: int | None = None) -> str:
        scope = self.scope
        if node.kind == "block":
            identity = digest(node.path + self.reader.file_digest(node.path))
            key = f"b{identity}-{node.start}-{node.end}"
        else:
            key = "r" + base64.urlsafe_b64encode(
                bytes.fromhex(node.id)
            ).decode().rstrip("=")
            # Both a call-site line and an overload ordinal can be reassigned
            # after an edit. Bind either to the actual authorized file.
            if not node.end or not focus or not node.start <= focus <= node.end:
                focus = None
            if focus:
                key += f"-{focus}"
            if focus or self.reader.has_overloads(node):
                scope += "\0" + self.reader.file_digest(node.path)
        return self.view + key + "." + digest(scope + key, 7)

    def resolve(self, ref: str) -> tuple[Declaration, int | None] | None:
        if not ref.startswith(self.view):
            return None
        key, _, stamp = ref.removeprefix(self.view).partition(".")
        match = re.fullmatch(r"r([\w-]{22})(?:-(\d{1,9}))?", key, re.ASCII)
        if match:
            node = self.reader.get(base64.urlsafe_b64decode(match[1] + "==").hex())
            focus = int(match[2]) if match[2] else None
            if node and self.reference(node, focus) == ref:
                return node, focus
            return None
        if stamp != digest(self.scope + key, 7):
            return None
        match = re.fullmatch(r"b([\w-]{14})-(\d{1,9})-(\d{1,9})", key, re.ASCII)
        if match:
            for path, checksum in self.reader.manifest().items():
                if digest(path + checksum) == match[1]:
                    first, last = int(match[2]), int(match[3])
                    if 1 <= first <= last <= self.reader.file_info(path)[1]:
                        return block(self.reader, path, first, last), None
        return None

    def cursor(self, offset: int, mode: str = "p") -> str:
        key = f"{mode}{offset}"
        return key + "." + digest(self.page_scope + key)

    def position(self, cursor: str | None) -> tuple[str, int] | None:
        if cursor is None:
            return "p", 0
        match = re.fullmatch(r"([ps])(\d{1,9})\.[\w-]{14}", cursor, re.ASCII)
        if match and self.cursor(int(match[2]), match[1]) == cursor:
            return match[1], int(match[2])
        return None
