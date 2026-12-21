"""FireLens command line. Machine output goes to stdout, progress to stderr."""

import argparse
import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING, get_args

if TYPE_CHECKING:
    from app.core.runtime import FireLensRuntime
    from app.indexing.indexer import IndexingProgress


def build_parser() -> argparse.ArgumentParser:
    from app.core.context import Detail, Expansion, Group, Task
    from app.core.models import RETRIEVAL_MODE_OPTIONS
    from app.interfaces.harnesses import CLIENTS

    parser = argparse.ArgumentParser(
        prog="firelens", description="Index and inspect local code."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("route", help="Recommend a first lookup from JSON on stdin")
    client = commands.add_parser(
        "client", help="Preview or apply a single project integration"
    )
    client.add_argument("action", choices=("install", "uninstall"))
    client.add_argument("client", choices=CLIENTS)
    client.add_argument(
        "--repository",
        default=".",
        help="Project directory (default: current directory)",
    )
    client.add_argument(
        "--mode",
        choices=("mcp", "skill", "guidance", "auto"),
        help="Default to the Pi skill or stdio MCP. Auto adds project routing or a static rule.",
    )
    client.add_argument(
        "--executable", help="Absolute firelens-mcp path, if installed separately"
    )
    client.add_argument(
        "--apply", action="store_true", help="Write the displayed project change"
    )
    context = commands.add_parser(
        "context", help="Find cited definitions, callers and tests"
    )
    context.add_argument(
        "--repository",
        default=".",
        help="Local repository (default: current directory)",
    )
    anchor = context.add_mutually_exclusive_group(required=True)
    anchor.add_argument("--symbol", help="Qualified or exact short name")
    anchor.add_argument("--at", metavar="PATH:LINE")
    anchor.add_argument("--query", help="Text or identifier")
    anchor.add_argument(
        "--queries",
        nargs="+",
        help="Two to five queries sharing one snapshot and budget",
    )
    anchor.add_argument(
        "--literal", help="Case-sensitive identifier or single-line text occurrences"
    )
    anchor.add_argument("--ref", help="Reopen an evidence reference")
    context.add_argument(
        "--expand", choices=get_args(Expansion), help="Focus a --ref on missing evidence"
    )
    anchor.add_argument("--diff", choices=("worktree", "staged"))
    context.add_argument(
        "--untracked", action="store_true", help="Include untracked worktree changes"
    )
    context.add_argument("--path", help="Limit only the initial anchor")
    context.add_argument("--task", choices=get_args(Task), default="locate")
    context.add_argument(
        "--include",
        type=lambda value: value.split(","),
        help="Comma-separated " + ", ".join(get_args(Group)),
    )
    context.add_argument("--detail", choices=get_args(Detail), default="auto")
    context.add_argument(
        "--budget", type=int, default=1600, help="128-8192 estimated tokens"
    )
    context.add_argument(
        "--cursor", help="Continue the same request on the same snapshot"
    )
    context.add_argument("--delta-from", help="Reuse an explicitly supplied receipt")
    context.add_argument(
        "--reuse",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Enable experimental local receipt storage for this request",
    )
    context.add_argument("--json", action="store_true", help="Output budgeted JSON")
    for name, description in (
        ("index", "Refresh an index"),
        ("status", "Inspect index freshness"),
    ):
        command = commands.add_parser(name, help=description)
        command.add_argument("repository", nargs="?", default=".")
    graph = commands.add_parser("graph", help="Export an interactive Graphify HTML graph")
    graph.add_argument("repository", nargs="?", default=".")
    graph.add_argument("--output", help="New HTML file (default: in the data directory)")
    graph.add_argument("--open", action="store_true", help="Open in the default browser")
    listing = commands.add_parser("list", help="List authorized indexes")
    listing.add_argument(
        "--all",
        action="store_true",
        help="Include missing projects and database sizes",
    )
    remove = commands.add_parser(
        "remove", help="Delete a project's cached indexes"
    )
    remove.add_argument("repository")
    prune = commands.add_parser(
        "prune", help="Preview cleanup of missing projects"
    )
    mode = prune.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run", action="store_true", help="Preview only (default)"
    )
    mode.add_argument(
        "--apply", action="store_true", help="Delete missing projects' indexes"
    )
    commands.add_parser(
        "clear-receipts",
        help="Clear all local receipts without changing source indexes",
    )
    search = commands.add_parser("search", help="Search a current index")
    search.add_argument("repository")
    search.add_argument("query")
    search.add_argument(
        "--mode", default="auto", help=", ".join(RETRIEVAL_MODE_OPTIONS)
    )
    search.add_argument("--top-k", type=int, default=5)
    search.add_argument("--path")
    search.add_argument("--backend", help=argparse.SUPPRESS)
    search.add_argument("--max-snippet-chars", type=int, default=12_000)
    return parser


def run(
    arguments: Sequence[str] | None = None, runtime: FireLensRuntime | None = None
) -> int:
    # A prompt hook runs on every turn. Leave indexing and SQLite unloaded.
    arguments = sys.argv[1:] if arguments is None else arguments
    if arguments and arguments[0] == "route":
        from app.interfaces.routing import run as run_router

        return run_router(arguments[1:])

    import json
    import sqlite3

    from app.core.config import Settings
    from app.core.context import ContextRequest
    from app.core.models import MIGRATION, RETIRED_MODES
    from app.core.runtime import build_runtime
    from app.storage.receipts import ReceiptStore

    args = build_parser().parse_args(arguments)
    try:
        if args.command == "client":
            from app.core.repositories import RepositoryResolver
            from app.interfaces.client_setup import plan

            resolver = runtime.resolver if runtime else RepositoryResolver(Settings())
            root = resolver.resolve(args.repository).root
            change = plan(
                root,
                args.client,
                args.action,
                mode=args.mode,
                executable=args.executable,
            )
            print(change.preview(), flush=True)
            if change.changed:
                if args.apply:
                    change.apply()
                    print("Applied the project change.")
                else:
                    print("Preview only. Repeat with --apply to write this change.")
            return 0
        if args.command == "context" and args.reuse is not None:
            settings = runtime.settings if runtime else Settings()
            services = build_runtime(settings.model_copy(update={"reuse": args.reuse}))
        else:
            services = runtime or build_runtime()
        if args.command == "clear-receipts":
            ReceiptStore(services.settings.data_dir).clear()
            print("Cleared local receipts.")
            return 0
        if args.command == "context":
            values = {name: getattr(args, name) for name in ContextRequest.model_fields}
            request = ContextRequest(**values)
            result = services.context(
                request,
                as_json=args.json,
                recipient="cli",
                progress_callback=_print_progress,
            )
            print(result.render(args.json))
            return 0
        if args.command == "graph":
            from contextlib import redirect_stdout

            from app.interfaces.graph import write_graph

            graph = services.graph(args.repository, progress_callback=_print_progress)
            # Graphify prints progress when it aggregates large graphs.
            with redirect_stdout(sys.stderr):
                path = write_graph(graph, services.settings.data_dir, args.output)
            print(path)
            if args.open:
                import webbrowser

                if not webbrowser.open(path.as_uri()):
                    print("Open the HTML file manually.", file=sys.stderr)
            return 0
        if args.command == "index":
            response = services.index_repository(
                args.repository, progress_callback=_print_progress
            )
        elif args.command == "status":
            response = services.get_index_status(args.repository)
        elif args.command == "remove":
            print(
                json.dumps(services.catalog.remove(args.repository), indent=2)
            )
            return 0
        elif args.command == "prune":
            entries = services.catalog.prune(apply=args.apply)
            print(json.dumps(entries, indent=2))
            if not args.apply:
                print(
                    "Preview only. Use prune --apply to delete these indexes.",
                    file=sys.stderr,
                )
            return 0
        elif args.command == "list":
            if args.all:
                entries = services.catalog.list_indexes()
            else:
                entries = [
                    entry.model_dump()
                    for entry in services.list_available_indexes()
                ]
            print(json.dumps(entries, indent=2))
            return 0
        else:
            if args.backend is not None or args.mode in RETIRED_MODES:
                raise ValueError(MIGRATION)
            response = services.search_code(
                repository_path=args.repository,
                query=args.query,
                mode=args.mode,
                top_k=args.top_k,
                path=args.path,
                max_snippet_chars=args.max_snippet_chars,
            )
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
        print(f"firelens: {error}", file=sys.stderr)
        return 2
    print(response.model_dump_json(indent=2))
    return 0


def _print_progress(event: IndexingProgress) -> None:
    print(
        f"[{event.stage}] {event.current}/{event.total} {event.message}",
        file=sys.stderr,
    )


def main() -> None:
    raise SystemExit(run())


if __name__ == "__main__":
    main()
