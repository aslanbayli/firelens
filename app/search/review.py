"""Relate bounded line changes to the declarations in each corresponding graph."""

from collections import defaultdict
from dataclasses import replace
from difflib import SequenceMatcher

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.core.context import ContextRequest
from app.indexing.git_snapshot import Review
from app.search.candidates import block
from app.search.evidence import (
    MAX_NODES,
    PRESETS,
    Change,
    Evidence,
    Selection,
    Traversal,
)
from app.storage.database import IndexReader


def _hunks(old: list[str], new: list[str]):
    """Limit quadratic comparison work on generated files and repeated lines."""
    first = 0
    while first < min(len(old), len(new)) and old[first] == new[first]:
        first += 1
    left, right = len(old), len(new)
    while min(left, right) > first and old[left - 1] == new[right - 1]:
        left -= 1
        right -= 1
    if first == left == right:
        return
    if (left - first) * (right - first) > 1_000_000:
        yield first, left, first, right, True
        return
    matcher = SequenceMatcher(None, old[first:left], new[first:right], autojunk=False)
    for op, a, b, c, d in matcher.get_opcodes():
        if op != "equal":
            yield first + a, first + b, first + c, first + d, False


def _lines(content: bytes) -> list[str]:
    lines = content.decode("utf-8", "replace").split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines


def _excerpt(lines, first, end, sign):
    section = []
    for line in lines[first : min(end, first + 4)]:
        line = line.removesuffix("\r")
        section.append(sign + (line[:300] + "…" if len(line) > 300 else line))
    if end - first > 4:
        section.append("…")
    return section


def _affected(reader, path, first, end):
    if first >= end:
        return {}
    nodes = reader.declarations(path, first + 1, end, MAX_NODES + 1)
    if enclosing := reader.at(path, first + 1):
        nodes.insert(0, enclosing)
    return {node.id: node for node in nodes}


def _pairs(review: Review):
    added, changed, deleted = review.after.changes(review.before.manifest)
    old_names = defaultdict(list)
    new_names = defaultdict(list)
    for path in deleted:
        old_names[review.before.manifest[path]].append(path)
    for path in added:
        new_names[review.after.manifest[path]].append(path)
    pairs = [(p, p) for p in changed]
    moved = set()
    for path in added:
        checksum = review.after.manifest[path]
        matches = old_names.get(checksum, [])
        if len(matches) == len(new_names[checksum]) == 1:
            pairs.append((matches[0], path))
            moved.add(matches[0])
        else:
            pairs.append((None, path))
    pairs.extend((path, None) for path in deleted if path not in moved)
    return sorted(pairs, key=lambda pair: pair[1] or pair[0])


def _in_scope(path, scope):
    return path and (not scope or path == scope or path.startswith(scope + "/"))


class ReviewSelection:
    def __init__(
        self,
        review: Review,
        before: IndexReader,
        after: IndexReader,
        request: ContextRequest,
        cancel: CancellationCallback | None,
    ):
        self.review = review
        self.before = before
        self.after = after
        self.request = request
        self.cancel = cancel
        self.groups = request.include or PRESETS["review"]
        self.changed = {}
        self.renamed = []
        self.notes = []
        self.capped = False
        self.comparisons = 0

    def add(self, node, action, previous, text, start, end):
        historical = action == "deleted"
        key = historical, node.id
        if key in self.changed:
            prior = self.changed[key]
            if text and text != prior.change.text and len(prior.change.text) < 2500:
                change = replace(
                    prior.change,
                    text=prior.change.text + "\n…\n" + text,
                    last=max(prior.change.last, end),
                )
                self.changed[key] = replace(prior, change=change)
            return
        if len(self.changed) >= MAX_NODES:
            self.capped = True
            return
        if "changes" in self.groups:
            role = "change"
        elif "definition" in self.groups:
            role = "definition"
        else:
            role = "anchor"
        self.changed[key] = Evidence(
            node,
            role,
            focus=start,
            historical=historical,
            anchor_only=role == "anchor",
            change=Change(
                action,
                previous,
                text if role == "change" else "",
                start,
                max(start, end),
            ),
        )

    def compare(self, old_path, new_path):
        old = _lines(self.review.before.sources.get(old_path, b""))
        new = _lines(self.review.after.sources.get(new_path, b""))
        if old_path and new_path and old_path != new_path:
            nodes = self.after.declarations(new_path)
            if not nodes:
                nodes = [block(self.after, new_path, 1, max(1, len(new)))]
            for node in nodes:
                previous = self.before.at(old_path, node.start)
                if previous:
                    self.renamed.append(previous)
                self.add(
                    node,
                    "renamed",
                    f"{old_path}:{node.start}",
                    "",
                    node.start,
                    node.end or node.start,
                )
            return
        if old == new:
            # Empty file addition, deletion, or a trailing newline-only change.
            old = old or ([""] if old_path else [])
            new = new or ([""] if new_path else [])
            hunks = [
                (max(0, len(old) - 1), len(old), max(0, len(new) - 1), len(new), False)
            ]
        else:
            hunks = _hunks(old, new)
        for a, b, c, d, coarse in hunks:
            raise_if_cancelled(self.cancel)
            self.comparisons += 1
            if self.comparisons > MAX_NODES:
                self.capped = True
                break
            if coarse:
                self.capped = True
                if "Large changes grouped by range." not in self.notes:
                    self.notes.append("Large changes grouped by range.")
            removed = _affected(self.before, old_path, a, b)
            current = _affected(self.after, new_path, c, d)
            # A pure removal inside a surviving function has no new changed line.
            for key in removed:
                if node := self.after.get(key):
                    current[key] = node
            historical = f"{old_path}:{a + 1}" if a < b else ""
            text = "\n".join(_excerpt(old, a, b, "-") + _excerpt(new, c, d, "+"))
            for node in current.values():
                prior = self.before.get(node.id)
                action = "modified" if prior else "added"
                start = min(max(c + 1, node.start), node.end or node.start)
                end = min(d, node.end or start)
                previous = ""
                lines = []
                if prior and a < b:
                    left = max(a, prior.start - 1)
                    right = min(b, prior.end or prior.start)
                    if left < right:
                        previous = f"{old_path}:{left + 1}"
                        lines.extend(_excerpt(old, left, right, "-"))
                if c < d:
                    lines.extend(_excerpt(new, start - 1, end, "+"))
                self.add(node, action, previous, "\n".join(lines), start, end)
            failed = new_path and self.after.file_issue(new_path)
            for key, node in removed.items():
                if key not in current and not failed:
                    start = max(a + 1, node.start)
                    deleted = "\n".join(
                        _excerpt(old, start - 1, min(b, node.end or b), "-")
                    )
                    self.add(
                        node, "deleted", "", deleted, start, min(b, node.end or start)
                    )
            if not current and (not removed or failed):
                if new_path:
                    first = max(1, min(c + 1, len(new)))
                    node = block(self.after, new_path, first, max(first, d))
                    self.add(
                        node,
                        "modified" if old_path else "added",
                        historical,
                        text,
                        first,
                        node.end,
                    )
                elif old_path:
                    node = block(self.before, old_path, a + 1, b)
                    self.add(node, "deleted", "", text, a + 1, b)
                note = f"{new_path or old_path}: text only for this range."
                if note not in self.notes:
                    self.notes.append(note)

    def select(self, scope: str | None) -> Selection:
        # Keep the full graph for related evidence. An excluded asset elsewhere
        # in the tree does not make a review of a specific source file partial.
        skipped = self.review.skipped
        if scope:
            skipped = sum(
                1 for path in self.review.skipped_paths if _in_scope(path, scope)
            )
        if skipped:
            self.notes.append(
                f"{skipped} binary, oversized or unsupported path(s) outside review."
            )
        for old_path, new_path in _pairs(self.review):
            if not (_in_scope(old_path, scope) or _in_scope(new_path, scope)):
                continue
            if self.comparisons >= MAX_NODES or len(self.changed) >= MAX_NODES:
                self.capped = True
                break
            raise_if_cancelled(self.cancel)
            self.compare(old_path, new_path)
        changed = list(self.changed.values())
        related = defaultdict(list)
        seen_nodes = set()
        earlier = Traversal(self.before, self.cancel, seen_nodes)
        current = Traversal(self.after, self.cancel, seen_nodes)
        seen = set(self.changed)
        anchors = [(entry.node, entry.historical) for entry in changed]
        anchors.extend((node, True) for node in self.renamed)
        for node, previous in anchors:
            if node.kind == "block":
                continue
            traversal = earlier if previous else current
            selection = traversal.select(node, self.request)
            self.capped |= selection.capped
            for item in selection.entries[1:]:
                key = previous, item.node.id
                if key not in seen:
                    seen.add(key)
                    related[item.role].append(replace(item, historical=previous))
        # One representative per group, followed by remaining changed symbols.
        entries = changed[:1]
        for group in related.values():
            entries.append(group[0])
        entries.extend(changed[1:])
        for group in related.values():
            entries.extend(group[1:])
        return Selection(entries, self.notes, self.capped)
