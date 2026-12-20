"""Local STDIO MCP server for coding-agent repository retrieval."""

import asyncio
import concurrent.futures
import threading
import time
from pathlib import Path
from typing import Annotated, Callable, Literal, TypeVar

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.types import ToolAnnotations
from pydantic import Field

from app import __version__
from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.core.context import ContextRequest, Detail, Group, Task
from app.core.models import (
    IndexRepositoryResponse,
    IndexStatusResponse,
    RetrievalMode,
    SearchResponse,
)
from app.core.runtime import FireLensRuntime, build_runtime
from app.indexing.indexer import (
    IndexingProgress,
)

PROGRESS_PERCENT_STEP = 10
PROGRESS_REPORT_TIMEOUT_SECONDS = 30.0
PROGRESS_WAIT_INTERVAL_SECONDS = 0.1
WorkerResult = TypeVar("WorkerResult")

SERVER_INSTRUCTIONS = (
    "Use firelens_context to locate implementations, follow relationships, or find exact occurrences. "
    "Cite numbered source directly. Use native reads for missing context."
)


class _ProgressThrottle:
    """Limit each indexing stage to percentage milestone notifications."""

    def __init__(self) -> None:
        self._last_bucket_by_stage: dict[str, int] = {}

    def should_report(self, event: IndexingProgress) -> bool:
        """Return whether an event starts a stage or crosses a 10% boundary."""

        if event.total <= 0:
            bucket = 0
        else:
            bounded_current = min(max(event.current, 0), event.total)
            percentage = (bounded_current * 100) // event.total
            bucket = percentage // PROGRESS_PERCENT_STEP

        previous_bucket = self._last_bucket_by_stage.get(event.stage)
        if previous_bucket is not None and bucket <= previous_bucket:
            return False

        self._last_bucket_by_stage[event.stage] = bucket
        return True


def _wait_for_progress_delivery(
    future: concurrent.futures.Future[object],
    cancellation_callback: Callable[[], bool],
) -> None:
    """Wait boundedly for one progress notification from a worker thread."""

    deadline = time.monotonic() + PROGRESS_REPORT_TIMEOUT_SECONDS
    while True:
        if cancellation_callback():
            future.cancel()
            raise_if_cancelled(cancellation_callback)

        remaining_seconds = deadline - time.monotonic()
        if remaining_seconds <= 0:
            future.cancel()
            raise TimeoutError("Timed out while reporting indexing progress")

        try:
            future.result(
                timeout=min(PROGRESS_WAIT_INTERVAL_SECONDS, remaining_seconds)
            )
            break
        except concurrent.futures.TimeoutError:
            if future.done():
                # Propagate a TimeoutError raised by the notification itself;
                # only an unfinished future represents a polling timeout.
                future.result()
            continue

    raise_if_cancelled(cancellation_callback)


async def _await_worker_cleanup(
    worker: asyncio.Task[WorkerResult],
) -> None:
    """Wait for a cancelled worker thread to release operation resources."""

    while not worker.done():
        try:
            await asyncio.wait({worker})
        except asyncio.CancelledError:
            # A client may repeat its cancellation while cleanup is underway.
            # The worker still needs to reach a safe cooperative boundary.
            continue
        except Exception:
            return

    if worker.cancelled():
        return

    try:
        worker.result()
    except Exception:
        # The original asyncio cancellation remains protocol-visible after
        # the synchronous operation acknowledges cancellation and exits.
        return


async def _run_cancellable_worker(
    operation: Callable[[CancellationCallback], WorkerResult],
) -> WorkerResult:
    """Run synchronous work and drain its thread before surfacing cancellation."""

    cancellation_requested = threading.Event()
    worker = asyncio.create_task(
        asyncio.to_thread(operation, cancellation_requested.is_set)
    )
    try:
        # asyncio.wait does not cancel the worker when this request task is
        # cancelled, so the thread remains awaitable during cleanup.
        await asyncio.wait({worker})
        return worker.result()
    except asyncio.CancelledError:
        cancellation_requested.set()
        await _await_worker_cleanup(worker)
        raise


async def _with_progress(ctx: Context, operation: Callable) -> WorkerResult:
    """Deliver bounded progress for both automatic and explicit builds."""

    event_loop = asyncio.get_running_loop()
    progress_sequence = 0
    progress_throttle = _ProgressThrottle()
    progress_delivery_failed = threading.Event()

    def run_indexing(cancellation_callback: CancellationCallback) -> WorkerResult:
        def report_progress(event: IndexingProgress) -> None:
            nonlocal progress_sequence
            raise_if_cancelled(cancellation_callback)
            if progress_delivery_failed.is_set():
                raise RuntimeError("Indexing progress delivery previously failed")
            if not progress_throttle.should_report(event):
                return
            progress_sequence += 1
            message = f"{event.stage}: {event.current}/{event.total} {event.message}"
            future = asyncio.run_coroutine_threadsafe(
                ctx.report_progress(float(progress_sequence), message=message),
                event_loop,
            )
            try:
                _wait_for_progress_delivery(future, cancellation_callback)
            except Exception:
                progress_delivery_failed.set()
                raise

        return operation(
            progress_callback=report_progress,
            cancellation_callback=cancellation_callback,
        )

    return await _run_cancellable_worker(run_indexing)


async def _index_repository_with_cancellation(
    services: FireLensRuntime,
    repository_path: str,
    ctx: Context,
) -> IndexRepositoryResponse:
    return await _with_progress(
        ctx, lambda **kwargs: services.index_repository(repository_path, **kwargs)
    )


async def _get_index_status_with_cancellation(
    services: FireLensRuntime,
    repository_path: str,
) -> IndexStatusResponse:
    """Run status inspection without abandoning its filesystem worker."""

    return await _run_cancellable_worker(
        lambda cancellation_callback: services.get_index_status(
            repository_path,
            cancellation_callback=cancellation_callback,
        )
    )


async def _search_code_with_cancellation(
    services: FireLensRuntime,
    *,
    repository_path: str,
    query: str,
    mode: RetrievalMode,
    top_k: int,
    path: str | None,
    max_snippet_chars: int,
) -> SearchResponse:
    """Run code search without abandoning its database worker."""

    def run_search(
        cancellation_callback: CancellationCallback,
    ) -> SearchResponse:
        return services.search_code(
            repository_path=repository_path,
            query=query,
            mode=mode,
            top_k=top_k,
            path=path,
            max_snippet_chars=max_snippet_chars,
            cancellation_callback=cancellation_callback,
        )

    return await _run_cancellable_worker(run_search)


def create_mcp_server(
    runtime: FireLensRuntime | None = None, *, profile: str | None = None
) -> MCPServer:
    """Create a configured server, optionally using a test runtime."""

    services = runtime or build_runtime()
    server = MCPServer(
        "firelens",
        version=__version__,
        instructions=SERVER_INSTRUCTIONS,
    )

    @server.tool(
        title="FireLens context",
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, open_world_hint=False
        ),
        structured_output=False,
    )
    async def firelens_context(
        ctx: Context,
        repository: str | None = None,
        symbol: str | None = None,
        at: str | None = None,
        query: str | None = None,
        queries: Annotated[list[str], Field(min_length=2, max_length=5)] | None = None,
        literal: str | None = None,
        diff: Literal["worktree", "staged"] | None = None,
        ref: str | None = None,
        path: str | None = None,
        task: Task = "locate",
        include: list[Group] | None = None,
        detail: Detail = "auto",
        budget: Annotated[int, Field(ge=128, le=8192)] = 1600,
        cursor: str | None = None,
        delta_from: str | None = None,
        untracked: bool = False,
    ) -> str:
        """Find code with line citations. Supply one anchor. For how something works, use a short query with task=understand for the implementation, a caller and a suggested test. Batch 2–5 related queries to share one snapshot and budget. Use symbol or at (path:line) with include for specific relationships. Use literal for exact occurrences in indexed files, including repeated sites. Reopen a ref with detail=implementation or inspect a local diff. Use native tools for simple reads."""
        if repository is not None and not Path(repository).is_absolute():
            raise ValueError("MCP requires an absolute repository path")
        request = ContextRequest(
            repository=repository,
            symbol=symbol,
            at=at,
            query=query,
            queries=queries,
            literal=literal,
            diff=diff,
            ref=ref,
            path=path,
            task=task,
            include=include,
            detail=detail,
            budget=budget,
            cursor=cursor,
            delta_from=delta_from,
            untracked=untracked,
        )
        params = ctx.session.client_params
        client = params.client_info.name if params and params.client_info else "unknown"
        result = await _with_progress(
            ctx,
            lambda **kwargs: services.context(
                request, recipient="mcp/" + client, **kwargs
            ),
        )
        return result.render()

    if (profile or services.settings.mcp_profile) != "compat":
        return server

    @server.tool(
        title="Index repository",
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
        structured_output=True,
    )
    async def index_repository(
        repository_path: Annotated[
            str,
            Field(
                min_length=1,
                max_length=4_096,
                description="Local repository path inside an allowed root.",
            ),
        ],
        ctx: Context,
    ) -> IndexRepositoryResponse:
        """Create or incrementally update a repository's local search index."""

        return await _index_repository_with_cancellation(
            services,
            repository_path,
            ctx,
        )

    @server.tool(
        title="Get index status",
        annotations=ToolAnnotations(
            read_only_hint=True,
            open_world_hint=False,
        ),
        structured_output=True,
    )
    async def get_index_status(
        repository_path: Annotated[
            str,
            Field(
                min_length=1,
                max_length=4_096,
                description="Local repository path to inspect.",
            ),
        ],
    ) -> IndexStatusResponse:
        """Check whether a repository index is missing, ready, stale, or indexing."""

        return await _get_index_status_with_cancellation(
            services,
            repository_path,
        )

    @server.tool(
        title="Search code",
        annotations=ToolAnnotations(
            read_only_hint=True,
            open_world_hint=False,
        ),
        structured_output=True,
    )
    async def search_code(
        repository_path: Annotated[
            str,
            Field(
                min_length=1,
                max_length=4_096,
                description="Indexed local repository path.",
            ),
        ],
        query: Annotated[
            str,
            Field(
                min_length=1,
                max_length=2_000,
                description=(
                    "Symbol, typo, or code question. Explicit fuzzy queries "
                    "are limited to 256 characters."
                ),
            ),
        ],
        mode: RetrievalMode = "auto",
        top_k: Annotated[int, Field(ge=1, le=20)] = 5,
        path: Annotated[str, Field(max_length=4_096)] | None = None,
        max_snippet_chars: Annotated[
            int,
            Field(
                ge=1,
                le=32_000,
                description=(
                    "Maximum characters in one complete source result. "
                    "Large results retain their location."
                ),
            ),
        ] = 12_000,
    ) -> SearchResponse:
        """Search an index and return complete symbol or file source units."""

        return await _search_code_with_cancellation(
            services,
            repository_path=repository_path,
            query=query,
            mode=mode,
            top_k=top_k,
            path=path,
            max_snippet_chars=max_snippet_chars,
        )

    return server


def main() -> None:
    """Run the FireLens MCP server over standard input/output."""

    create_mcp_server().run(transport="stdio")


if __name__ == "__main__":
    main()
