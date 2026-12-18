"""Immutable authorization boundary between discovery, extraction and storage."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.indexing.file_io import read_regular_file
from app.indexing.languages import language_for
from app.indexing.walker import walk


@dataclass(frozen=True)
class Limits:
    file_bytes: int = 1_000_000
    files: int = 10_000
    entries: int = 100_000
    total_bytes: int = 128 * 1024 * 1024


@dataclass(frozen=True)
class Snapshot:
    sources: dict[str, bytes]
    manifest: dict[str, str]
    digest: str

    @classmethod
    def from_sources(cls, sources: dict[str, bytes]) -> "Snapshot":
        manifest = {
            path: hashlib.sha256(body).hexdigest() for path, body in sources.items()
        }
        digest = hashlib.sha256()
        for path in sorted(manifest):
            digest.update(path.encode() + b"\0" + manifest[path].encode())
        return cls(sources, manifest, digest.hexdigest())

    def changes(
        self, previous: dict[str, str]
    ) -> tuple[list[str], list[str], list[str]]:
        added = self.manifest.keys() - previous.keys()
        deleted = previous.keys() - self.manifest.keys()
        changed = [
            p
            for p in previous.keys() & self.manifest.keys()
            if previous[p] != self.manifest[p]
        ]
        return sorted(added), sorted(changed), sorted(deleted)


class SourceTypes:
    @staticmethod
    def supports(path: Path) -> bool:
        return language_for(path.as_posix()) is not None


def scan(
    root: Path, limits: Limits, cancel: CancellationCallback | None = None
) -> Snapshot:
    paths = walk(
        root,
        max_file_size=limits.file_bytes,
        max_files=limits.files,
        max_entries=limits.entries,
        cancellation_callback=cancel,
        adapter_registry=SourceTypes(),
        check_binary=False,
    )
    sources = {}
    total = 0
    for relative in paths:
        raise_if_cancelled(cancel)
        path = root / relative
        if path.resolve(strict=True) != path:
            raise OSError("File changed during discovery")
        _, content = read_regular_file(path, byte_limit=limits.file_bytes + 1)
        if len(content) > limits.file_bytes or b"\0" in content:
            continue
        total += len(content)
        if total > limits.total_bytes:
            raise ValueError("Repository exceeds the configured source byte limit")
        sources[relative.as_posix()] = content
    return Snapshot.from_sources(sources)
