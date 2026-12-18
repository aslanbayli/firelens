"""Isolated reference adapters. Run only by the evaluator with python -I -B."""

import contextlib
import json
import sys
from pathlib import Path


def search(runtime, root, question, mode, **options):
    response = runtime.search_code(
        root, question, mode=mode, top_k=20, max_snippet_chars=700, **options
    )
    lines = []
    for result in response.ranked_results:
        lines.append(
            f"{result.file_path}:{result.start_line} {result.symbol_name or ''}"
        )
        lines.extend("  " + line for line in result.snippet.splitlines())
    return "\n".join(lines)


def original(spec, root):
    archive = Path(spec["archive"])
    if (archive / "app/indexing/version.py").read_text().splitlines()[
        -1
    ] != 'INDEX_FORMAT_VERSION = "4"':
        raise ValueError("Expected a clean FireLens v4 archive")
    sys.path.insert(0, str(archive))
    from app.indexing.embedder import FakeEmbedder

    from app.core.config import Settings
    from app.core.runtime import build_runtime

    # v4 requires vectors at build time even for its purely lexical retrieval.
    settings = Settings(
        _env_file=None,
        data_dir=root.parent / "legacy",
        allowed_roots=[root],
        embedding_provider=FakeEmbedder.provider,
        embedding_model=FakeEmbedder.model,
        embedding_revision=None,
        embedding_dimension=8,
        graph_seed_mode="lexical",
    )
    runtime = build_runtime(
        settings, embedder_factory=lambda: FakeEmbedder(dimension=8)
    )
    indexed = runtime.index_repository(root)
    if indexed.file_count + indexed.error_count != len(spec["paths"]):
        raise ValueError("Legacy control did not attempt the same files")
    return [
        {
            "rejected": indexed.error_count,
            "answers": {
                f"v4_{mode}": search(runtime, root, question, mode, backend="python")
                for mode in ("lexical", "graph")
            },
        }
        for question in spec["queries"]
    ]


def graph_query(paths, root):
    """Build the unmodified local Graphify graph once for this snapshot."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from app.indexing.graphify_worker import restrict_io

    restrict_io(root.parent)
    from graphify.build import build_from_json
    from graphify.extract import extract
    from graphify.serve import _query_graph_text

    raw = extract(
        [root / path for path in paths],
        root=root,
        cache_root=root.parent / "upstream",
        parallel=False,
    )
    graph = build_from_json(raw, directed=True, root=root)

    def query(text, budget):
        return _query_graph_text(
            graph, text, depth=2, token_budget=budget, seed_root=root
        ).replace(str(root) + "/", "")

    return query


def upstream(spec, root):
    query = graph_query(spec["paths"], root)
    return [
        {str(budget): query(text, budget) for budget in spec["budgets"]}
        for text in spec["queries"]
    ]


def interactive():
    """A private worker serves one staged snapshot for the paired G arm."""
    with contextlib.redirect_stdout(sys.stderr):
        query = graph_query(json.loads(sys.stdin.readline()), Path.cwd())
    for line in sys.stdin:
        text, budget = json.loads(line)
        with contextlib.redirect_stdout(sys.stderr):
            result = query(text, budget)
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--interactive"]:
        interactive()
        raise SystemExit
    spec = json.load(sys.stdin)
    with contextlib.redirect_stdout(sys.stderr):
        result = (original if "archive" in spec else upstream)(spec, Path.cwd())
    print(json.dumps(result))
