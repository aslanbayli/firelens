"""Index lifecycle and snapshot-bound readers shared by CLI, MCP and the UI."""

import sqlite3
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.core.config import Settings
from app.core.coordinator import RepositoryCoordinator
from app.core.models import IndexRepositoryResponse, IndexStatusResponse
from app.core.repositories import RepositoryResolver, ResolvedRepository
from app.indexing.graph_provider import GraphProvider
from app.indexing.indexer import (
    ProgressCallback,
    choose_provider,
    index_to_sqlite,
    is_current,
    policy_id,
)
from app.indexing.snapshot import Snapshot, scan
from app.storage.database import FORMAT, IndexReader, SQLiteIndexStore
from app.storage.locking import DatabaseLockBusyError


def warnings_for(meta: dict) -> list[str]:
    warnings = list(meta["diagnostics"])
    if meta.get("issue_count", 0) > len(warnings):
        warnings.append(
            f"{meta['issue_count']} files with parser warnings. Showing a sample."
        )
    if not meta["fts5"]:
        warnings.insert(
            0,
            "SQLite FTS5 unavailable. Exact, fuzzy and structural lookup remain available.",
        )
    return warnings


def _status(repo: ResolvedRepository, state: str, meta=None, changes=((), (), ())):
    fields = dict(
        repository_path=str(repo.root),
        database_path=str(repo.database_path),
        status=state,
    )
    if not meta:
        legacy = (
            repo.database_path.parents[2]
            / repo.database_path.parent.name
            / "firelens.db"
        )
        if state == "missing" and legacy.is_file():
            fields["warnings"] = [
                "An older cache is preserved. Run firelens index to build format 5."
            ]
        return IndexStatusResponse(**fields)
    added, changed, deleted = changes
    return IndexStatusResponse(
        **fields,
        index_format_version=meta["format"],
        timestamp_of_index=meta["timestamp"],
        generation=meta["generation"],
        provider=meta["provider"],
        capabilities=meta["capabilities"],
        file_count=meta["files"],
        symbol_count=meta["symbols"],
        graph_node_count=meta["nodes"],
        graph_edge_count=meta["edges"],
        reused_ast_count=meta.get("cache_hits", 0),
        lexical_document_count=meta["blocks"],
        unresolved_graph_fact_count=meta["unresolved"],
        warnings=warnings_for(meta),
        added_file_count=len(added),
        changed_file_count=len(changed),
        deleted_file_count=len(deleted),
        changed_paths=sorted([*added, *changed, *deleted])[:20],
    )


class IndexService:
    def __init__(
        self,
        settings: Settings,
        resolver: RepositoryResolver,
        coordinator: RepositoryCoordinator,
        provider: GraphProvider | None = None,
    ):
        self.settings = settings
        self.resolver = resolver
        self.coordinator = coordinator
        self.provider = provider or choose_provider(settings)
        self.policy = policy_id(settings, self.provider)

    def index_repository(
        self,
        repository_path: str | Path,
        progress_callback: ProgressCallback | None = None,
        cancellation_callback: CancellationCallback | None = None,
    ) -> IndexRepositoryResponse:
        repo = self.resolver.resolve(repository_path)
        start = time.perf_counter()
        with self.coordinator.indexing(
            repo.root, lambda: raise_if_cancelled(cancellation_callback)
        ):
            meta, changes, refreshed = index_to_sqlite(
                repo.root,
                SQLiteIndexStore(repo.database_path),
                self.settings,
                self.provider,
                progress_callback,
                cancellation_callback,
            )
        status = _status(repo, "ready", meta, changes)
        return IndexRepositoryResponse(
            **status.model_dump(),
            refreshed=refreshed,
            elapsed_time=time.perf_counter() - start,
        )

    def get_index_status(
        self,
        repository_path: str | Path,
        cancellation_callback: CancellationCallback | None = None,
    ) -> IndexStatusResponse:
        raise_if_cancelled(cancellation_callback)
        repo = self.resolver.resolve(repository_path)
        if self.coordinator.is_indexing(repo.root):
            return _status(repo, "indexing")
        if not repo.database_path.is_file():
            return _status(repo, "missing")
        try:
            with SQLiteIndexStore(repo.database_path).reader() as reader:
                snapshot = scan(repo.root, self.settings.limits, cancellation_callback)
                current = is_current(reader, repo.root, snapshot, self.policy)
                return _status(
                    repo,
                    "ready" if current else "stale",
                    reader.metadata,
                    snapshot.changes(reader.manifest()),
                )
        except DatabaseLockBusyError:
            return _status(repo, "indexing")
        except (sqlite3.DatabaseError, KeyError, ValueError):
            return _status(repo, "stale")

    @contextmanager
    def current(
        self,
        repo: ResolvedRepository,
        cancel: CancellationCallback | None = None,
        progress: ProgressCallback | None = None,
        *,
        refresh=True,
    ) -> Iterator[IndexReader]:
        """Never mix live source with a stale graph, including after racing a writer."""
        with self._verified(
            repo, repo.database_path, None, refresh, cancel, progress
        ) as reader:
            yield reader

    @contextmanager
    def view(
        self,
        repo: ResolvedRepository,
        name: str,
        snapshot: Snapshot,
        cancel: CancellationCallback | None,
        progress: ProgressCallback | None,
    ) -> Iterator[IndexReader]:
        if name not in {"H", "S", "W", "U"}:
            raise ValueError("Unknown snapshot view")
        path = repo.database_path.parent / "views" / name / "firelens.db"
        with self._verified(repo, path, snapshot, True, cancel, progress) as reader:
            yield reader

    @contextmanager
    def _verified(
        self,
        repo: ResolvedRepository,
        path: Path,
        frozen: Snapshot | None,
        refresh: bool,
        cancel: CancellationCallback | None,
        progress: ProgressCallback | None,
    ) -> Iterator[IndexReader]:
        store = SQLiteIndexStore(path)
        lease = path if frozen is not None else repo.root
        for attempt in range(2):
            raise_if_cancelled(cancel)
            if path.is_file():
                with self.coordinator.searching(lease), ExitStack() as resources:
                    reader = self._admit(store, resources, cancel)
                    if reader:
                        snapshot = frozen or scan(
                            repo.root, self.settings.limits, cancel
                        )
                        if is_current(reader, repo.root, snapshot, self.policy):
                            yield reader
                            return
            if not refresh or attempt:
                raise ValueError(
                    "Missing or stale index. Run firelens index or use native file tools."
                )
            if frozen is None:
                self.index_repository(repo.root, progress, cancel)
            else:
                with self.coordinator.indexing(
                    lease, lambda: raise_if_cancelled(cancel)
                ):
                    index_to_sqlite(
                        repo.root,
                        store,
                        self.settings,
                        self.provider,
                        progress,
                        cancel,
                        frozen=frozen,
                    )

    @staticmethod
    def _admit(store, resources, cancel):
        # Readers briefly take an exclusive admission lock before sharing
        # the database. Another reader is not an indexing failure. Never
        # wait indefinitely for a cross-process writer on a context request.
        deadline = time.monotonic() + 0.25
        while True:
            raise_if_cancelled(cancel)
            try:
                return resources.enter_context(store.reader())
            except DatabaseLockBusyError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.005)
            except (sqlite3.DatabaseError, KeyError, ValueError):
                # An unreadable cache can be rebuilt from authorized inputs.
                return None

    def indexed_roots(self) -> list[Path]:
        """Discover authorized roots without promising that their files are current."""
        results = []
        for path in sorted(
            (self.settings.data_dir / f"v{FORMAT}").glob("*/firelens.db")
        ):
            try:
                with SQLiteIndexStore(path).reader() as reader:
                    repo = self.resolver.resolve(reader.metadata["root"])
                    if repo.database_path == path:
                        results.append(repo.root)
            except (
                DatabaseLockBusyError,
                OSError,
                ValueError,
                KeyError,
                sqlite3.DatabaseError,
            ):
                continue
        return results

    def list_available_indexes(self) -> list[IndexStatusResponse]:
        """Check each current snapshot before exposing a status to the caller."""
        return [self.get_index_status(root) for root in self.indexed_roots()]
