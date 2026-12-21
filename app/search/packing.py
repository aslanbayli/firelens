"""Fit whole, cited source evidence under both serialized output limits."""

import re
import sqlite3
from dataclasses import dataclass

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.core.context import ContextRequest, ContextResult, Status, safe_text
from app.indexing.graph_provider import Declaration
from app.search.evidence import Evidence, Selection
from app.search.focus import focused_lines, statement
from app.search.handles import Navigation
from app.search.reuse import Reuse
from app.storage.database import IndexReader

LEVELS = {
    "implementation": ["implementation", "excerpt", "outline", "signature", "location"],
    "excerpt": ["excerpt", "outline", "signature", "location"],
    "outline": ["outline", "signature", "location"],
    "signature": ["signature", "location"],
    "location": ["location"],
}


@dataclass(frozen=True)
class Slice:
    first: int
    last: int
    text: str
    numbers: tuple[int, ...] = ()

    @property
    def line_numbers(self):
        return self.numbers or range(self.first, self.last + 1)

    def location(self, path):
        return f"{path}:{self.first}" + (
            f"-{self.last}" if self.last > self.first else ""
        )


class Source:
    def __init__(self, content: bytes):
        self.content = content
        self.lines = content.decode("utf-8", "replace").split("\n")

    def section(self, first: int, last: int) -> Slice:
        text = "\n".join(
            line.removesuffix("\r") for line in self.lines[first - 1 : last]
        )
        return Slice(first, last, safe_text(text))

    def selected(self, numbers) -> Slice:
        """Keep the mapping to the original source across gaps in an excerpt."""
        ordered = tuple(sorted(set(numbers)))
        if len(ordered) == ordered[-1] - ordered[0] + 1:
            return self.section(ordered[0], ordered[-1])
        text = "\n".join(self.lines[n - 1].removesuffix("\r") for n in ordered)
        return Slice(ordered[0], ordered[-1], safe_text(text), ordered)

    def unseen(self, piece: Slice, covered: set[int]) -> Slice | None:
        """Subtract only whole lines already visible in this file and view."""
        if not covered or covered.isdisjoint(piece.line_numbers):
            return piece
        remaining = [n for n in piece.line_numbers if n not in covered]
        if not remaining:
            return None
        return self.selected(remaining)

    def test_excerpt(self, node, focus) -> Slice:
        if node.end - node.start < 10:
            return self.section(node.start, node.end)
        # Parameter tables and the final checks can be far from the call.
        numbers = set(statement(self.lines, focus, node.end))
        for n in range(node.start, min(node.start + 8, node.end + 1)):
            if "parametrize" in self.lines[n - 1] or ".each(" in self.lines[n - 1]:
                numbers.update(range(n, min(n + 6, node.end + 1)))
                break
        else:
            # A setup call can be followed by the read and assignment that
            # actually produce the asserted value. Skip short blank gaps.
            if focus > node.start and self.lines[focus - 2].strip():
                numbers.add(focus - 1)
            after = max(numbers) + 1
            nearby = [
                n
                for n in range(after, min(after + 5, node.end + 1))
                if self.lines[n - 1].strip()
                and not self.lines[n - 1].lstrip().startswith(("#", "//"))
            ]
            numbers.update(nearby[:2])
        checks = focused_lines(self.lines, node, "test_assertions", focus)
        numbers.update(checks)
        if not checks and len(numbers) <= 2:
            return self.section(max(node.start, focus - 1), min(node.end, focus + 3))
        return self.selected(numbers)

    def caller_excerpt(self, node, focus) -> Slice:
        first, last = max(node.start, focus - 1), min(node.end, focus + 2)
        last = max(last, statement(self.lines, focus, node.end)[-1])
        numbers = set(range(first, last + 1))
        numbers.update(focused_lines(self.lines, node, "enclosing_condition", focus))
        # Show nearby uses of the returned value. These are textual hints
        # within this declaration, not additional resolved graph edges.
        assignment = re.match(
            r"\s*(?:(?:let|const|var)\s+)?(\w+)\s*:?=(?!=)", self.lines[focus - 1]
        )
        if not assignment or last == node.end:
            return self.selected(numbers)
        name = re.compile(rf"\b{re.escape(assignment[1])}\b")
        uses = [
            n
            for n in range(last + 1, min(node.end + 1, focus + 81))
            if name.search(self.lines[n - 1])
        ]
        # Bound uses independently of the call's length and its guards.
        # Keep the final use even when there are many intermediate checks.
        if len(uses) > 4:
            uses = [*uses[:3], uses[-1]]
        for n in uses:
            numbers.add(n)
            if re.match(r"\s*(?:while|for|if)\b", self.lines[n - 2]):
                numbers.add(n - 1)
        return self.selected(numbers)

    def signature(self, node: Declaration) -> Slice | None:
        if node.end is None or node.kind in {"file", "block"}:
            return None
        if node.signature_end and node.start_byte is not None:
            start = node.start_byte
            line = self.content.rfind(b"\n", 0, start) + 1
            if not self.content[line:start].strip():
                start = line
            text = self.content[start : node.signature_end].decode("utf-8", "replace")
            text = text.replace("\r\n", "\n").rstrip()
            return Slice(node.start, node.start + text.count("\n"), safe_text(text))
        if node.language == "python":
            return None
        first = self.lines[node.start - 1].rstrip()
        if "{" in first:
            first = first.partition("{")[0].rstrip()
        return Slice(node.start, node.start, safe_text(first))


class Packer:
    def __init__(
        self,
        reader: IndexReader,
        request: ContextRequest,
        nav: Navigation,
        as_json: bool,
        cancel: CancellationCallback | None,
        previous: Navigation | None = None,
        reuse: Reuse | None = None,
    ):
        self.reader = reader
        self.request = request
        self.nav = nav
        self.previous = previous
        self.reuse = reuse
        self.as_json = as_json
        self.cancel = cancel
        self.sources = {}
        self.outlines = {}

    def navigation(self, entry: Evidence) -> Navigation:
        return self.previous if entry.historical and self.previous else self.nav

    def source(self, entry: Evidence) -> Source:
        nav = self.navigation(entry)
        key = nav.view, entry.node.path
        if key not in self.sources:
            self.sources[key] = Source(nav.reader.source(entry.node.path))
        return self.sources[key]

    def expansion(self, node: Declaration, focus: int | None) -> Selection:
        entry = Evidence(node, "definition", focus=focus)
        if self.request.expand == "implementation":
            return Selection([entry])
        numbers = focused_lines(
            self.source(entry).lines, node, self.request.expand, focus
        )
        if not numbers:
            return Selection()
        return Selection(
            [Evidence(node, "definition", "candidate", focus=focus, lines=numbers)]
        )

    def desired(self, entry: Evidence) -> str:
        if self.request.expand == "implementation":
            return "implementation"
        if entry.anchor_only:
            return "location"
        if entry.lines:
            return "location" if self.request.detail == "location" else "excerpt"
        if self.request.detail == "auto":
            if self.request.task == "debug" and entry.focus:
                if entry.role == "caller":
                    return "excerpt"
                node = entry.node
                # A compact failing body can include setup far above the
                # trace. Reserve roughly two thirds of the budget for links.
                if (
                    entry.role == "definition"
                    and node.kind in ("function", "method")
                    and node.start_byte is not None
                    and node.end_byte is not None
                    and node.end_byte - node.start_byte <= self.request.budget
                ):
                    return "implementation"
            groups = self.request.include or ()
            trace = self.request.task == "locate" and (
                "callers" in groups or "tests" in groups
            )
            if trace and entry.role in ("caller", "test") and entry.focus:
                return "excerpt"
            if entry.role == "definition":
                node = entry.node
                if (
                    (trace or self.request.task == "understand")
                    and node.kind not in ("file", "block")
                    and node.end is not None
                    and node.end - node.start < 32
                ):
                    return "implementation"
                # A line lookup must show the cited line even deep in a body.
                if entry.focus and self.request.task in ("debug", "locate"):
                    return "excerpt"
        if self.request.task == "understand" and self.request.detail in (
            "auto",
            "implementation",
        ):
            if not self.request.include and entry.role in (
                "caller",
                "test",
                "match",
                "callee",
            ):
                return "excerpt"
            if self.request.detail == "auto" and entry.role == "definition":
                return "outline" if self.outline(entry) else "excerpt"
        if self.request.detail != "auto":
            return self.request.detail
        if entry.role == "definition":
            if entry.confidence == "name match":
                return "excerpt"
            if self.request.task == "debug" or entry.node.kind in ("file", "block"):
                return "excerpt"
            return "signature"
        if entry.role in ("match", "change"):
            return "excerpt"
        if entry.role == "example" or (
            entry.role == "test" and self.request.task == "test"
        ):
            return "excerpt"
        if entry.role == "callee" and self.request.task == "debug":
            return "signature"
        return "location"

    def outline(self, entry: Evidence) -> Slice | None:
        node = entry.node
        if node.end is None:
            return None
        nav = self.navigation(entry)
        key = nav.view, node.id
        if key not in self.outlines:
            nested = nav.reader.declarations(
                node.path,
                node.start,
                node.end,
                12,
                public_only=self.request.task == "understand",
            )
            lines = [
                f"{other.start}  {other.qualified_name}"
                for other in nested
                if other.id != node.id
            ]
            self.outlines[key] = (
                Slice(node.start, node.end, safe_text("\n".join(lines[:10])))
                if lines
                else None
            )
        return self.outlines[key]

    def material(self, entry: Evidence, level: str) -> Slice | None:
        node = entry.node
        if entry.lines:
            # A focused expression or literal cannot be replaced by an
            # unrelated outline of nested declarations when space runs out.
            return (
                self.source(entry).selected(entry.lines) if level == "excerpt" else None
            )
        if level == "outline":
            return self.outline(entry)
        if level == "excerpt" and entry.change and entry.change.text:
            edit = entry.change
            return Slice(edit.first, edit.last, safe_text(edit.text))
        source = self.source(entry)
        if level == "signature":
            return source.signature(node)
        if level == "implementation" and node.end is not None:
            return source.section(node.start, node.end)
        if level == "excerpt" and node.end is not None:
            focus = entry.focus or node.start
            if not node.start <= focus <= node.end:
                return None
            if entry.role == "test" and entry.focus:
                return source.test_excerpt(node, focus)
            if entry.role == "caller" and entry.focus:
                return source.caller_excerpt(node, focus)
            if entry.role == "match" and entry.focus:
                return source.section(
                    max(node.start, focus - 1), min(focus + 1, node.end)
                )
            if (
                entry.role == "definition"
                and entry.focus
                and self.request.task in ("debug", "locate")
                and self.request.detail == "auto"
            ):
                # Include the enclosing condition and the code following the
                # failing line, retaining the smaller window on tight budgets.
                numbers = set(
                    range(max(node.start, focus - 12), min(node.end, focus + 12) + 1)
                )
                numbers.update(
                    focused_lines(source.lines, node, "enclosing_condition", focus)
                )
                window = source.selected(numbers)
                if len(window.text.encode()) <= self.request.budget:
                    return window
            if (
                entry.role == "definition"
                and not entry.focus
                and node.kind in ("method", "function")
                and self.request.task == "understand"
                and self.request.detail == "auto"
            ):
                numbers = set(range(node.start, min(node.start + 4, node.end + 1)))
                for kind in ("enclosing_condition", "error_handling", "return_value"):
                    numbers.update(focused_lines(source.lines, node, kind, None))
                if len(numbers) > 4:
                    return source.selected(numbers)
            first = max(node.start, focus - 2)
            return source.section(first, min(first + 6, node.end))
        return None

    def minimal(self, entry: Evidence) -> dict:
        node = entry.node
        item = {
            "group": entry.role,
            "location": node.location,
            "name": node.qualified_name,
            "detail": "location",
            "ref": self.navigation(entry).reference(node, entry.focus),
        }
        if label := self.navigation(entry).label:
            item["snapshot"] = label
        if entry.change:
            item["action"] = entry.change.action
            if entry.change.previous:
                item["previous"] = entry.change.previous
        if entry.confidence:
            item["confidence"] = entry.confidence
        if entry.site:
            item["site"] = entry.site
        if entry.role == "literal":
            item["lines"] = list(entry.lines)
            item.pop("name")
        if entry.via:
            item["via"] = list(entry.via)
        if self.reuse and self.reuse.consider(self, entry, item["ref"]):
            item["unchanged"] = True
        elif self.desired(entry) != "location":
            item["reduced"] = True
        return item

    def fits(self, result: ContextResult) -> bool:
        return result.fits(self.request.budget, self.as_json)

    def pack(self, selection: Selection, status: Status = "ok") -> ContextResult:
        if self.reuse and status != "ambiguous":
            try:
                result = self._pack(selection, status, self.reuse.token)
                if result.receipt:
                    self.reuse.save(self, result)
                raise_if_cancelled(self.cancel)
                return result
            except (OSError, sqlite3.Error):
                # A failed receipt write must not suppress any evidence.
                pass
        self.reuse = None
        return self._pack(selection, status)

    def _pack(
        self, selection: Selection, status: Status = "ok", receipt: str | None = None
    ) -> ContextResult:
        position = self.nav.position(self.request.cursor)
        if position is None:
            return ContextResult(
                "stale", notes=["Cursor expired. Repeat without cursor."]
            )
        mode, start = position
        if mode == "s" and self.request.ref:
            return self.page_source(selection.entries[0], start, receipt)
        entries = selection.entries[start:]
        if not entries:
            return ContextResult("stale", notes=["Restart the request without cursor."])
        # Reserve the longer status before packing. A full budget must never
        # prevent us from disclosing an omitted group or shortened source.
        result = ContextResult(
            "partial" if status == "ok" else status,
            receipt=receipt,
            truncated=selection.capped,
        )
        accepted = []

        def reserve(entry):
            raise_if_cancelled(self.cancel)
            result.items.append(self.minimal(entry))
            previous = result.cursor
            count = len(result.items)
            result.cursor = (
                self.nav.cursor(start + count) if count < len(entries) else None
            )
            if not self.fits(result):
                result.items.pop()
                result.cursor = previous
                return False
            accepted.append(entry)
            return True

        # Give each group a citation before upgrading the primary source.
        groups = set()
        for entry in entries:
            if entry.role in groups or not reserve(entry):
                break
            groups.add(entry.role)
        if not accepted:
            entry = entries[0]
            item = self.minimal(entry)
            item.pop("via", None)
            item.pop("site", None)
            item["name"] = entry.node.name[:48]
            item["reduced"] = True
            result.items = [item]
            result.cursor = self.nav.cursor(start + 1) if len(entries) > 1 else None
            result.status = "partial" if status == "ok" else status
            if not self.fits(result):
                return ContextResult(
                    "overflow",
                    items=[
                        {"group": entry.role, "detail": "location", "ref": item["ref"]}
                    ],
                    notes=["Path exceeds budget. Reopen with a larger budget."],
                    receipt=receipt,
                )
            accepted.append(entry)

        # A parser warning qualifies the evidence. Give it space before
        # spending the rest of the budget on longer source excerpts.
        for message in selection.notes[:5]:
            result.notes.append(safe_text(message[:240]))
            if not self.fits(result):
                result.notes.pop()
                break
        covered = {}
        for index, entry in enumerate(entries):
            if index >= len(accepted) and not reserve(entry):
                break
            raise_if_cancelled(self.cancel)
            wanted = self.desired(entry)
            original = result.items[index]
            path = entry.node.path
            if original.get("unchanged"):
                continue
            seen = covered.setdefault((self.navigation(entry).view, path), set())
            for level in LEVELS[wanted]:
                if level == "location":
                    break
                piece = self.material(entry, level)
                if not piece or not piece.text:
                    continue
                # Outlines, signatures and patch text may cover only fragments.
                whole_lines = (
                    level in {"implementation", "excerpt"} and not entry.change
                )
                item = original.copy()
                if whole_lines:
                    if self.reuse and (prior := self.reuse.covered.get(item["ref"])):
                        remaining = self.source(entry).unseen(piece, prior)
                        if remaining is None:
                            continue
                        if remaining is not piece:
                            item["delta"] = True
                            piece = remaining
                    remaining = self.source(entry).unseen(piece, seen)
                    if remaining is not piece:
                        item["shared"] = True
                        piece = remaining
                if piece:
                    item.update(
                        source=piece.text,
                        detail="excerpt"
                        if item.get("shared") or item.get("delta")
                        else level,
                        range=piece.location(path),
                    )
                    if piece.numbers:
                        item["lines"] = list(piece.numbers)
                    if whole_lines and entry.node.kind != "block":
                        item["source_complete"] = (
                            piece.first == entry.node.start
                            and piece.last == entry.node.end
                            and len(piece.line_numbers) == piece.last - piece.first + 1
                        )
                if level == wanted:
                    item.pop("reduced", None)
                result.items[index] = item
                if self.fits(result):
                    if piece and whole_lines:
                        seen.update(piece.line_numbers)
                    break
                result.items[index] = original
                if self.request.ref and level == "implementation" and len(entries) == 1:
                    return self.page_source(entry, 0, receipt)
        if status == "ok" and not (
            result.truncated
            or result.cursor
            or any(i.get("reduced") for i in result.items)
        ):
            result.status = "ok"
        return result

    def page_source(
        self, entry: Evidence, offset: int, receipt: str | None
    ) -> ContextResult:
        """Explicit implementation expansion may continue even across one long line."""
        source = self.material(entry, "implementation")
        if source is None or offset >= len(source.text):
            return ContextResult(
                "stale", notes=["Implementation unavailable. Reopen by location."]
            )
        text = source.text
        first = source.first + text.count("\n", 0, offset)
        item = self.minimal(entry)
        item["detail"] = "excerpt"
        item["source_complete"] = False
        result = ContextResult("partial", [item], receipt=receipt)

        def through(end: int):
            section = text[offset:end]
            item["source"] = section
            item["range"] = Slice(
                first, first + section.removesuffix("\n").count("\n"), section
            ).location(entry.node.path)
            result.cursor = self.nav.cursor(end, "s") if end < len(text) else None
            return self.fits(result)

        low, high = offset, min(len(text), offset + 3 * self.request.budget)
        while low < high:
            mid = (low + high + 1) // 2
            if through(mid):
                low = mid
            else:
                high = mid - 1
        if low == offset:
            return ContextResult(
                "overflow",
                items=[{"group": entry.role, "detail": "location", "ref": item["ref"]}],
                notes=["Increase budget to expand."],
                receipt=receipt,
            )
        if low < len(text) and (newline := text.rfind("\n", offset, low)) >= offset:
            low = newline + 1
        through(low)
        return result
