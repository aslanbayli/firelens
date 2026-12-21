"""Bounded, directed evidence paths. A static test path is always a suggestion."""

from collections import Counter, defaultdict, deque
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
    "understand": ("definition", "callers", "callees", "tests", "bases"),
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
    lines: tuple[int, ...] = ()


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
        self.admitted = {}

    def _prepare(self, node, lookups, *, focus=None, tests=False):
        """Share one neighbor allowance across all requested directions and kinds."""
        raise_if_cancelled(self.cancel)
        pending = {}
        for kinds, direction in lookups:
            key = node.id, kinds, direction
            if key not in self.cache:
                pending[key] = []
        if not pending:
            return
        identity = self.reader.metadata["generation"], node.id
        if len(self.seen) >= MAX_NODES and identity not in self.seen:
            self.capped = True
            return
        self.seen.add(identity)
        for key in pending:
            _, kinds, direction = key
            calls = kinds == ("calls",)
            pending[key] = self.reader.neighbors(
                node.id,
                kinds,
                direction,
                MAX_NEIGHBORS + 1,
                focus=focus if calls and direction == "outgoing" else None,
                balance_tests=tests and calls and direction == "incoming",
            )
            self.cache[key] = []
        admitted = self.admitted.setdefault(node.id, set())
        for rank in range(max(map(len, pending.values()))):
            for key, rows in pending.items():
                if rank >= len(rows):
                    continue
                row = rows[rank]
                if row.node.id not in admitted and len(admitted) >= MAX_NEIGHBORS:
                    self.capped = True
                    continue
                admitted.add(row.node.id)
                self.cache[key].append(row)

    def adjacent(self, node, kinds, direction):
        key = node.id, kinds, direction
        if key not in self.cache:
            self._prepare(node, [(kinds, direction)], tests=True)
        return self.cache.get(key, [])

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
        # Preserve shortest paths first. At equal depth, show an example
        # from each file before another large suite can fill the budget.
        rounds = defaultdict(list)
        counts = Counter()
        for entry in sorted(
            results, key=lambda e: (e.node.path, e.node.start, e.node.id)
        ):
            depth = len(entry.via)
            key = depth, entry.node.path
            rounds[depth, counts[key]].append(entry)
            counts[key] += 1
        return [entry for key in sorted(rounds) for entry in rounds[key]]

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
        if group == "imports":
            # Upstream often supplies both a module and an imported symbol
            # for the same import statement. Prefer one concrete destination.
            by_path = {}
            for entry in results:
                path = entry.node.path
                if path not in by_path or by_path[path].node.kind == "file":
                    by_path[path] = entry
            return list(by_path.values())
        return results

    def examples(self, node: Declaration) -> list[Evidence]:
        """Prefer members of actual subclasses, then similar same-scope names."""
        owner = node
        if node.kind == "method":
            name = node.qualified_name.rpartition(".")[0]
            classes = self.reader.exact(name, node.path, 2)
            if len(classes) != 1:
                return []
            owner = classes[0]
        examples = {}
        if owner.kind == "class":
            bases = [owner] + [
                item.node for item in self.adjacent(owner, ("inherits",), "outgoing")
            ]
            for base in bases:
                for item in self.adjacent(base, ("inherits",), "incoming"):
                    child = item.node
                    if child.id == owner.id:
                        continue
                    example = child
                    if node.kind == "method":
                        members = self.reader.exact(
                            f"{child.qualified_name}.{node.name}", child.path, 2
                        )
                        if len(members) != 1:
                            continue
                        example = members[0]
                    examples[example.id] = Evidence(
                        example,
                        "example",
                        "inferred",
                        (child.qualified_name, base.qualified_name),
                    )
        if node.kind in {"method", "function"}:
            scope = node.qualified_name.rpartition(".")[0]
            siblings = self.reader.declarations(
                node.path,
                owner.start if owner != node else 1,
                owner.end if owner != node and owner.end else 2**31,
                MAX_NEIGHBORS + 1,
            )
            if len(siblings) > MAX_NEIGHBORS:
                self.capped = True
            for sibling in siblings[:MAX_NEIGHBORS]:
                if (
                    sibling.kind == node.kind
                    and sibling.id != node.id
                    and sibling.qualified_name.rpartition(".")[0] == scope
                    and sibling.name.split("_", 1)[0] == node.name.split("_", 1)[0]
                    and not node.name.startswith("_")
                ):
                    examples[sibling.id] = Evidence(sibling, "example", "same scope")
        if len(examples) > MAX_NEIGHBORS:
            self.capped = True
        return list(examples.values())[:MAX_NEIGHBORS]

    def select(
        self, node: Declaration, request: ContextRequest, focus: int | None = None
    ) -> Selection:
        groups = request.include or PRESETS[request.task]
        if not request.include and request.task == "understand" and node.kind == "file":
            groups = ("definition", "imports", "callees")
        lookups = []
        for group in groups:
            if group == "imports" and node.kind != "file":
                continue  # Imports are looked up on the enclosing module.
            if group in DIRECT or group == "tests":
                direction, kinds, _ = DIRECT["callers" if group == "tests" else group]
                lookups.append((kinds, direction))
        if request.task == "implement" and not request.include and node.kind == "class":
            lookups.append((("inherits",), "incoming"))
        self._prepare(
            node,
            lookups,
            focus=focus if request.task == "debug" else None,
            tests="tests" in groups,
        )
        entries = [
            Evidence(
                node,
                "definition" if "definition" in groups else "anchor",
                focus=focus,
                anchor_only="definition" not in groups,
            )
        ]
        related = []
        if request.task == "implement" and not request.include:
            related.append(self.examples(node))
        for group in groups:
            if group == "tests":
                related.append(self.tests(node))
            elif group in DIRECT:
                batch = self.direct(node, group)
                if (
                    group == "references"
                    and "callers" in groups
                    and not request.include
                ):
                    caller_paths = {
                        item.node.path for item in self.direct(node, "callers")
                    }
                    batch = [
                        entry
                        for entry in batch
                        if entry.node.kind != "file"
                        or entry.node.path not in caller_paths
                    ]
                if group == "callers" and "tests" in groups:
                    batch = [entry for entry in batch if not entry.node.is_test]
                related.append(batch)
        if not request.include and request.task == "understand" and node.kind != "file":
            # A first explanation needs an example of each relationship.
            # Explicit groups still return the full bounded traversal.
            related = [batch[:1] for batch in related]
        # Give every requested group one chance before a high-degree group
        # receives its second entry. Never send the same source twice.
        seen = {node.id}
        for rank in range(max(map(len, related), default=0)):
            for items in related:
                if rank < len(items) and items[rank].node.id not in seen:
                    seen.add(items[rank].node.id)
                    entries.append(items[rank])
        notes = []
        if request.include:
            for group in groups:
                if group in DIRECT:
                    role = DIRECT[group][2]
                    if not any(entry.role == role for entry in entries):
                        notes.append(
                            f"No resolved {group} shown. Use literal for text occurrences."
                        )
        if "callees" in groups and (count := self.reader.unresolved_count(node.id)):
            notes.append(f"{count} unresolved call site(s)")
        return Selection(entries, notes, self.capped)
