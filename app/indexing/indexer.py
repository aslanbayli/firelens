"""Build one complete structural generation from authorized repository bytes."""

import hashlib
import importlib.metadata
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.core.config import Settings
from app.indexing.graph import PythonProvider
from app.indexing.graph_provider import GraphProvider
from app.indexing.graphify_provider import VERSION, GraphifyProvider
from app.indexing.snapshot import Snapshot, scan
from app.storage.database import IndexReader, SQLiteIndexStore


@dataclass(frozen=True)
class IndexingProgress:
    stage: str
    current: int
    total: int
    message: str


ProgressCallback = Callable[[IndexingProgress], None]


def choose_provider(settings: Settings) -> GraphProvider:
    if settings.graph_provider == "graphify":
        try:
            if importlib.metadata.version("graphifyy") == VERSION:
                return GraphifyProvider(timeout=settings.graph_timeout)
        except importlib.metadata.PackageNotFoundError:
            pass
    return PythonProvider()


def policy_id(settings: Settings, provider: GraphProvider) -> str:
    policy = [
        settings.graph_provider,
        provider.name,
        getattr(provider, "grammars", ()),
        repr(settings.limits),
        "source-policy-11",
    ]
    return hashlib.sha256(json.dumps(policy).encode()).hexdigest()


def is_current(
    reader: IndexReader, root: Path, snapshot: Snapshot, policy: str
) -> bool:
    meta = reader.metadata
    return (
        meta["root"] == str(root)
        and meta["policy"] == policy
        and meta.get("symbol_terms") is True
        and meta["digest"] == snapshot.digest
    )


def index_to_sqlite(
    root: Path,
    store: SQLiteIndexStore,
    settings: Settings,
    provider: GraphProvider,
    progress: ProgressCallback | None = None,
    cancel: CancellationCallback | None = None,
    *,
    frozen: Snapshot | None = None,
) -> tuple[dict, tuple[list[str], list[str], list[str]], bool]:
    def report(stage, message, current=0, total=1):
        raise_if_cancelled(cancel)
        if progress:
            progress(IndexingProgress(stage, current, total, message))
        raise_if_cancelled(cancel)

    policy = policy_id(settings, provider)
    with store.writer(cancel):
        report("scan", "Checking authorized files")
        snapshot = frozen if frozen is not None else scan(root, settings.limits, cancel)
        previous = {}
        fragments = {}
        if store.db_path.is_file():
            try:
                with store.read_connection() as db:
                    reader = IndexReader(db)
                    if is_current(reader, root, snapshot, policy):
                        report("ready", "Index is current", 1)
                        return reader.metadata, ([], [], []), False
                    previous = reader.manifest()
                    if (
                        reader.metadata["root"] == str(root)
                        and reader.metadata["policy"] == policy
                        and provider.can_reuse(previous, snapshot.manifest)
                    ):
                        fragments = reader.reusable_fragments(snapshot.manifest, cancel)
            except (sqlite3.DatabaseError, KeyError, ValueError):
                previous = {}
        changes = snapshot.changes(previous)
        report(
            "graph", f"Extracting {len(snapshot.sources)} files with {provider.name}"
        )
        batch = provider.extract(snapshot.sources, cancel, fragments=fragments)
        if settings.graph_provider == "graphify" and isinstance(
            provider, PythonProvider
        ):
            batch.diagnostics.insert(
                0, f"Graphify {VERSION} unavailable. Using the Python fallback."
            )
        report("promote", "Verifying and writing the new generation")
        meta = store.promote(
            root,
            snapshot,
            batch,
            policy,
            lambda: (
                (
                    Snapshot.from_sources(frozen.sources)
                    if frozen is not None
                    else scan(root, settings.limits, cancel)
                ).digest
            ),
            cancel,
        )
    if progress:
        try:
            progress(IndexingProgress("ready", 1, 1, "Index ready"))
        except Exception:
            # Delivery can fail after the atomic switch. The build succeeded.
            pass
    return meta, changes, True
