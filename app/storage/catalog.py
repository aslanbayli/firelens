"""Manage current-format databases, including standalone Git views."""

import sqlite3
from contextlib import ExitStack
from pathlib import Path

from app.core.repositories import RepositoryResolver
from app.storage.database import FORMAT, IndexReader, SQLiteIndexStore
from app.storage.locking import DatabaseLockBusyError


class IndexCatalog:
    def __init__(self, resolver: RepositoryResolver):
        self.resolver = resolver
        self.directory = resolver.data_dir / f"v{FORMAT}"

    def list_indexes(self):
        entries = []
        for directory in sorted(self.directory.glob("*")):
            try:
                entry = self._inspect(directory)
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                sqlite3.Error,
                DatabaseLockBusyError,
            ):
                # Never infer that a repository is missing from an unreadable index.
                continue
            if entry:
                entries.append(entry)
        return entries

    def prune(self, *, apply=False):
        entries = []
        for entry in self.list_indexes():
            if entry["status"] != "missing":
                continue
            if apply:
                # Recheck identity and absence under exclusive locks.
                entry = self._inspect(
                    Path(entry["index_directory"]), delete=True
                )
                if not entry or not entry["removed"]:
                    continue
            entries.append(entry)
        return entries

    def remove(self, repository: str | Path):
        repo = self.resolver.resolve(repository, allow_missing=True)
        entry = self._inspect(
            repo.database_path.parent, delete=True, target=repo.root
        )
        if not entry:
            raise ValueError("No index for this repository")
        return entry

    def _inspect(self, directory: Path, *, delete=False, target=None):
        if directory.resolve() != directory:
            raise ValueError("Invalid index directory")
        paths = [directory / "firelens.db"]
        paths.extend(
            directory / "views" / name / "firelens.db" for name in "HSWU"
        )
        with ExitStack() as locks:
            databases = []
            roots = set()
            size = 0
            for path in paths:
                try:
                    path.lstat()
                except FileNotFoundError:
                    continue
                store = SQLiteIndexStore(path)
                if delete:
                    locks.enter_context(store.removal_lock())
                    with store.read_connection() as connection:
                        roots.add(IndexReader(connection).metadata["root"])
                else:
                    reader = locks.enter_context(store.reader())
                    roots.add(reader.metadata["root"])
                size += path.stat().st_size
                databases.append(path)

            if not databases:
                return None
            if len(roots) != 1:
                raise ValueError("Inconsistent repository metadata")
            stored_root = roots.pop()
            if not isinstance(stored_root, str):
                raise ValueError("Invalid repository metadata")
            root = Path(stored_root)
            if not root.is_absolute() or (
                target is not None and root != target
            ):
                raise ValueError("Unexpected repository path")
            repo = self.resolver.resolve(root, allow_missing=True)
            if repo.root != root or repo.database_path.parent != directory:
                raise ValueError("Unexpected index location")

            try:
                root.lstat()
                status = "available"
            except FileNotFoundError:
                status = "missing"
            removed = delete and (target is not None or status == "missing")
            if removed:
                # Keep persistent lock files and any unrelated files intact.
                for path in databases:
                    path.unlink()
            return dict(
                repository_path=str(root),
                index_directory=str(directory),
                status=status,
                size_bytes=size,
                removed=removed,
            )
