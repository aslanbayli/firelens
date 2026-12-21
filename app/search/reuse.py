"""Explicit, content-checked deltas. A receipt never grants access to a file."""

import hashlib
import os
import secrets
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.core.config import Settings
from app.core.context import ContextRequest, ContextResult
from app.indexing.git import GitRepository, GitUnavailable
from app.search.evidence import Evidence
from app.search.handles import Navigation
from app.storage.receipts import Coverage, ReceiptStore, fingerprint

if TYPE_CHECKING:
    from app.search.packing import Packer


def _scope(settings, nav, recipient, cancel):
    meta = nav.reader.metadata
    root = Path(meta["root"])
    status = root.stat()
    git = GitRepository(root, cancel).identity() if (root / ".git").exists() else None
    return fingerprint(
        [
            "receipt-1",
            meta["format"],
            meta["policy"],
            str(root),
            status.st_dev,
            status.st_ino,
            status.st_uid,
            status.st_gid,
            status.st_mode,
            os.getuid(),
            sorted(str(p) for p in settings.allowed_roots),
            git,
            settings.recipient,
            recipient,
            nav.view,
        ]
    )


class Reuse:
    def __init__(self, store: ReceiptStore, scope: str, parent: str | None):
        self.store = store
        self.scope = scope
        # A bare URL-safe token can start with '-' and look like a CLI option.
        self.token = "r" + secrets.token_urlsafe(17)
        self.parent, self.prior = store.lookup(scope, parent)
        self.candidates = {}
        self.covered: dict[str, set[int]] = {}

    @classmethod
    def begin(
        cls,
        settings: Settings,
        request: ContextRequest,
        nav: Navigation,
        recipient: str,
        cancel: CancellationCallback | None,
    ) -> "Reuse | None":
        if not settings.reuse:
            return None
        try:
            scope = _scope(settings, nav, recipient, cancel)
            parent = None if request.ref else request.delta_from
            return cls(ReceiptStore(settings.data_dir), scope, parent)
        except (OSError, sqlite3.Error, ValueError, TypeError, GitUnavailable):
            # A missing Git identity or unusable private cache disables deltas.
            return None

    def _fingerprints(self, packer: "Packer", entry: Evidence):
        node = entry.node
        nav = packer.navigation(entry)
        if node.end is None or entry.role in {"alternative", "match", "literal"}:
            return None
        if (
            node.kind not in {"file", "block"}
            and len(nav.reader.exact(node.qualified_name, node.path, 2)) != 1
        ):
            return None
        mode = []
        if nav.view not in {"S", "s", "w", "u"}:
            path = Path(nav.reader.metadata["root"]) / node.path
            info = path.stat(follow_symlinks=False)
            mode = [info.st_uid, info.st_gid, info.st_mode]
        source = packer.source(entry)
        # Expansion renders whole lines, including adjacent inline expressions.
        # A change to any returned byte must invalidate earlier coverage.
        body = "\n".join(source.lines[node.start - 1 : node.end]).encode()
        relationship = [entry.role, entry.site, entry.confidence, entry.via]
        if entry.change:
            relationship.extend(
                [entry.change.action, entry.change.previous, entry.change.text]
            )
        return (
            fingerprint([nav.view, node.id, mode]),
            hashlib.sha256(body).hexdigest(),
            fingerprint(relationship),
        )

    def consider(self, packer: "Packer", entry: Evidence, ref: str) -> bool:
        """Remember a candidate in memory. Persist only final rendered sources."""
        self.candidates[ref] = entry
        if not self.prior or packer.request.ref:
            return False
        keys = self._fingerprints(packer, entry)
        if keys is None:
            return False
        identity, body, relationship = keys
        detail = packer.desired(entry)
        automatic_body = detail == "implementation" and packer.request.detail == "auto"
        covered = set()
        for prior in self.prior:
            if prior.identity != identity:
                continue
            if prior.body != body:
                # Never reach back through an edit, even after a revert.
                break
            if prior.relationship != relationship:
                continue
            if detail == "location" or prior.detail == "implementation":
                return True
            if prior.detail == "excerpt" and not entry.change:
                if detail not in {"excerpt", "signature"} and not automatic_body:
                    continue
                # Only displayed whole lines count. A byte-limited page can
                # include fragments, and a sparse excerpt can have gaps.
                first = entry.node.start + prior.first
                last = entry.node.start + prior.last
                if not entry.node.start <= first <= last <= entry.node.end:
                    continue
                source = packer.source(entry)
                if prior.lines:
                    if not all(prior.first <= n <= prior.last for n in prior.lines):
                        continue
                    section = source.selected(entry.node.start + n for n in prior.lines)
                else:
                    section = source.section(first, last)
                if prior.content == fingerprint(section.text):
                    covered.update(section.line_numbers)
            elif prior.detail == detail:
                piece = packer.material(entry, detail)
                if (
                    piece
                    and prior.first == piece.first - entry.node.start
                    and prior.last == piece.last - entry.node.start
                    and prior.content == fingerprint(piece.text)
                ):
                    return True
        if covered:
            piece = packer.material(entry, detail)
            if piece and covered.issuperset(piece.line_numbers):
                return True
            if detail == "excerpt" or automatic_body:
                self.covered[ref] = covered
        return False

    def save(self, packer: "Packer", result: ContextResult):
        records = []
        for item in result.items:
            raise_if_cancelled(packer.cancel)
            if not item.get("source"):
                continue
            entry = self.candidates[item["ref"]]
            keys = self._fingerprints(packer, entry)
            if keys is None:
                continue
            first, _, last = item["range"].rsplit(":", 1)[1].partition("-")
            start = entry.node.start
            records.append(
                Coverage(
                    *keys,
                    item["detail"],
                    int(first) - start,
                    int(last or first) - start,
                    fingerprint(item["source"]),
                    [n - start for n in item["lines"]] if item.get("lines") else None,
                )
            )
        raise_if_cancelled(packer.cancel)
        self.store.issue(self.scope, self.token, self.parent, records)
