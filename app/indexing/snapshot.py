"""Immutable authorization boundary between discovery, extraction and storage."""

import hashlib
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.indexing.file_io import read_regular_file, source_directory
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


def scan(
    root: Path,
    limits: Limits,
    cancel: CancellationCallback | None = None,
    *,
    selected: set[str] | None = None,
) -> Snapshot:
    root = root.resolve(strict=True)
    paths = walk(
        root,
        max_file_size=limits.file_bytes,
        max_files=limits.files,
        max_entries=limits.entries,
        cancellation_callback=cancel,
        check_binary=False,
        selected=selected,
    )
    sources = {}
    total = 0
    for parent, siblings in groupby(paths, key=lambda path: path.parent):
        raise_if_cancelled(cancel)
        with source_directory(root, parent) as directory:
            for relative in siblings:
                raise_if_cancelled(cancel)
                name = relative.name if directory is not None else root / relative
                _, content = read_regular_file(
                    name, directory=directory, byte_limit=limits.file_bytes + 1
                )
                if len(content) > limits.file_bytes or b"\0" in content:
                    continue
                total += len(content)
                if total > limits.total_bytes:
                    raise ValueError(
                        "Repository exceeds the configured source byte limit"
                    )
                sources[relative.as_posix()] = content
    return Snapshot.from_sources(sources)
