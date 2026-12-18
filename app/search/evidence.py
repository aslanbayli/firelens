"""Bounded, directed evidence paths. A static test path is always a suggestion."""

from collections import deque
from dataclasses import dataclass, field

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.core.context import ContextRequest
from app.indexing.graph_provider import Declaration
from app.storage.database import IndexReader

PRESETS = {
    "locate": ("definition",),
    "refactor": ("definition", "callers", "tests", "references"),
    "test": ("definition", "tests", "callers"),
    "debug": ("definition", "callees", "tests", "callers"),
    "review": ("changes", "definition", "callers", "tests", "references"),
    "implement": ("definition", "bases", "references", "tests"),
    "understand": ("definition", "imports", "callees", "bases"),
}
DIRECT = {
    "callers": ("incoming", ("calls",), "caller"),
    "callees": ("outgoing", ("calls",), "callee"),
    "references": ("incoming", ("references", "imports", "overrides"), "reference"),
    "bases": ("outgoing", ("inherits",), "base"),
    "imports": ("outgoing", ("imports",), "import"),
}
MAX_NEIGHBORS = 20
MAX_NODES = 100


@dataclass(frozen=True)
class Change:
    action: str
    previous: str
    text: str
    first: int
    last: int


@dataclass(frozen=True)
class Evidence:
    node: Declaration
    role: str
    confidence: str = ""
    via: tuple[str, ...] = ()
    site: str = ""
    focus: int | None = None
    anchor_only: bool = False
    historical: bool = False
    change: Change | None = None


@dataclass
class Selection:
    entries: list[Evidence] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    capped: bool = False


class Traversal:
    def __init__(
        self,
        reader: IndexReader,
        cancel: CancellationCallback | None,
        seen: set | None = None,
    ):
        self.reader = reader
        self.cancel = cancel
        self.seen = set() if seen is None else seen
        self.capped = False
        self.cache = {}

    def adjacent(self, node, kinds, direction):
        raise_if_cancelled(self.cancel)
        key = node.id, kinds, direction
        if key in self.cache:
            return self.cache[key]
        identity = self.reader.metadata["generation"], node.id
        if len(self.seen) >= MAX_NODES and identity not in self.seen:
            self.capped = True
            return []
        self.seen.add(identity)
        rows = self.reader.neighbors(node.id, kinds, direction, MAX_NEIGHBORS + 1)
        if len(rows) > MAX_NEIGHBORS:
            self.capped = True
        self.cache[key] = rows[:MAX_NEIGHBORS]
        return self.cache[key]

    def tests(self, anchor: Declaration) -> list[Evidence]:
        queue = deque([(anchor, (anchor.qualified_name,))])
        visited = {anchor.id}
        results = []
        while queue:
            current, chain = queue.popleft()
            for item in self.adjacent(current, ("calls",), "incoming"):
                other = item.node
                if other.id in visited:
                    continue
                visited.add(other.id)
                via = (other.qualified_name, *chain)
                if other.is_test:
                    results.append(
                        Evidence(other, "test", "inferred", via, focus=item.edge.line)
                    )
                elif len(chain) < 2:
                    queue.append((other, via))
        return sorted(
            results, key=lambda e: (len(e.via), e.node.path, e.node.start, e.node.id)
        )

    def direct(self, anchor: Declaration, group: str) -> list[Evidence]:
        direction, kinds, role = DIRECT[group]
        if group == "imports":
            anchor = self.reader.module(anchor.path) or anchor
        results = []
        for item in self.adjacent(anchor, kinds, direction):
            other, edge = item.node, item.edge
            incoming = direction == "incoming"
            source, target = (other, anchor) if incoming else (anchor, other)
            site = f"{source.path}:{edge.line}" if edge.line else ""
            results.append(
                Evidence(
                    other,
                    role,
                    edge.confidence,
                    (source.qualified_name, target.qualified_name),
                    site,
                    edge.line if incoming else None,
                )
            )
        return results

    def select(
        self, node: Declaration, request: ContextRequest, focus: int | None = None
    ) -> Selection:
        groups = request.include or PRESETS[request.task]
        entries = [
            Evidence(
                node,
                "definition" if "definition" in groups else "anchor",
                focus=focus,
                anchor_only="definition" not in groups,
            )
        ]
        related = []
        for group in groups:
            if group == "tests":
                related.append(self.tests(node))
            elif group in DIRECT:
                related.append(self.direct(node, group))
        # Give every requested group one chance before a high-degree group
        # receives its second entry. Never send the same source twice.
        seen = {node.id}
        for rank in range(max(map(len, related), default=0)):
            for items in related:
                if rank < len(items) and items[rank].node.id not in seen:
                    seen.add(items[rank].node.id)
                    entries.append(items[rank])
        notes = []
        if "callees" in groups and (count := self.reader.unresolved_count(node.id)):
            notes.append(f"{count} unresolved call site(s)")
        return Selection(entries, notes, self.capped)
