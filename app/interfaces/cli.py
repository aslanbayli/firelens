"""FireLens command line. Machine output goes to stdout, progress to stderr."""

import argparse
import sqlite3
import sys
from collections.abc import Sequence

from app.core.models import MIGRATION, RETIRED_MODES, RETRIEVAL_MODE_OPTIONS
from app.core.runtime import FireLensRuntime, build_runtime
from app.indexing.indexer import IndexingProgress


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="firelens", description="Index and inspect local code."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name, description in (
        ("index", "Refresh an index"),
        ("status", "Inspect index freshness"),
    ):
        command = commands.add_parser(name, help=description)
        command.add_argument("repository", nargs="?", default=".")
    commands.add_parser("list", help="List authorized indexes")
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
    args = build_parser().parse_args(arguments)
    try:
        services = runtime or build_runtime()
        if args.command == "index":
            response = services.index_repository(
                args.repository, progress_callback=_print_progress
            )
        elif args.command == "status":
            response = services.get_index_status(args.repository)
        elif args.command == "list":
            import json

            print(
                json.dumps(
                    [entry.model_dump() for entry in services.list_available_indexes()],
                    indent=2,
                )
            )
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
