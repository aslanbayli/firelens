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
    def __init__(self, reader: IndexReader, request: ContextRequest):
        self.reader = reader
        meta = reader.metadata
        self.scope = meta["root"] + "\0" + meta["policy"]
        query = request.model_dump_json(exclude={"repository", "cursor"})
        self.page_scope = self.scope + "\0" + meta["generation"] + "\0" + query

    def reference(self, node: Declaration) -> str:
        if node.kind == "block":
            content = self.reader.source(node.path)
            identity = digest(node.path + hashlib.sha256(content).hexdigest())
            key = f"b{identity}-{node.start}-{node.end}"
        else:
            key = "r" + base64.urlsafe_b64encode(
                bytes.fromhex(node.id)
            ).decode().rstrip("=")
        return key + "." + digest(self.scope + key, 7)

    def resolve(self, ref: str) -> Declaration | None:
        key, _, stamp = ref.partition(".")
        if stamp != digest(self.scope + key, 7):
            return None
        if re.fullmatch(r"r[\w-]{22}", key, re.ASCII):
            return self.reader.get(base64.urlsafe_b64decode(key[1:] + "==").hex())
        match = re.fullmatch(r"b([\w-]{14})-(\d{1,9})-(\d{1,9})", key, re.ASCII)
        if match:
            for path, checksum in self.reader.manifest().items():
                if digest(path + checksum) == match[1]:
                    return block(self.reader, path, int(match[2]), int(match[3]))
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
