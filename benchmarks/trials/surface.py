"""Serve one predeclared trial arm over stdio, without launching a model or client."""

import argparse
import asyncio
import importlib.metadata
import sys
from pathlib import Path
from typing import Annotated, Literal

# Launch by absolute filename with python -I from an isolated pilot worktree.
# Only the trusted benchmark checkout is allowed to provide application modules.
if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.types import ToolAnnotations
from pydantic import Field

from app.core.config import Settings
from app.core.context import ContextRequest, Detail
from app.core.runtime import build_runtime
from app.indexing.graphify_provider import VERSION
from app.interfaces.mcp_server import (
    SERVER_INSTRUCTIONS,
    _with_progress,
    create_mcp_server,
)
from benchmarks.trials.graph_control import GraphifyControl

READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, open_world_hint=False
)
BasicGroup = Literal[
    "definition", "callers", "callees", "references", "bases", "imports"
]
Budget = Annotated[int, Field(ge=128, le=8192)]


def basic(runtime):
    server = MCPServer("firelens", instructions=SERVER_INSTRUCTIONS)

    @server.tool(
        title="FireLens context", annotations=READ_ONLY, structured_output=False
    )
    async def firelens_context(
        ctx: Context,
        symbol: str | None = None,
        at: str | None = None,
        query: str | None = None,
        ref: str | None = None,
        path: str | None = None,
        include: list[BasicGroup] | None = None,
        detail: Detail = "auto",
        budget: Budget = 1600,
        cursor: str | None = None,
    ) -> str:
        """Find definitions and direct relationships. Supply one symbol, at (path:line), query or ref. Use native tools for simple reads."""
        if include is None:
            include = ["definition"] if ref else ["definition", "callers"]
        request = ContextRequest(
            symbol=symbol,
            at=at,
            query=query,
            ref=ref,
            path=path,
            include=include,
            detail=detail,
            budget=budget,
            cursor=cursor,
        )
        answer = await _with_progress(
            ctx, lambda **options: runtime.context(request, **options)
        )
        return answer.render()

    return server


def graphify(control):
    server = MCPServer("graphify")

    @server.tool(title="Graphify query", annotations=READ_ONLY, structured_output=False)
    async def graphify_query(
        query: Annotated[str, Field(min_length=1, max_length=2000)],
        budget: Budget = 1600,
    ) -> str:
        """Query the local code graph up to two hops from matching symbols. Use native tools for simple reads."""
        return await control.query(query, budget)

    return server


async def serve(arm, repository, data):
    root = repository.resolve(strict=True)
    cache = data.resolve()
    if not root.is_dir() or cache.is_relative_to(root) or root.is_relative_to(cache):
        raise ValueError("Use separate source and per-attempt cache directories")
    if importlib.metadata.version("graphifyy") != VERSION:
        raise RuntimeError("Trial requires the pinned Graphify wheel")
    if arm == "G":
        control = GraphifyControl(root)
        try:
            await graphify(control).run_stdio_async()
        finally:
            await control.close()
        return
    settings = Settings(
        data_dir=cache,
        allowed_roots=[root],
        reuse=arm == "D",
        graph_provider="graphify",
        mcp_profile="compact",
    )
    runtime = build_runtime(settings)
    server = basic(runtime) if arm == "B" else create_mcp_server(runtime)
    await server.run_stdio_async()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=["B", "C", "D", "G"])
    parser.add_argument("--repository", required=True, type=Path)
    parser.add_argument("--data", required=True, type=Path)
    options = parser.parse_args()
    asyncio.run(serve(options.arm, options.repository, options.data))
