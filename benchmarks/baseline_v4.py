"""Run with the v4 interpreter from a clean archive of 7a8b1db, never a live tree."""

import json
import platform
import resource
import statistics
import sys
import tempfile
import time
from pathlib import Path


def main():
    root = Path.cwd()
    if (root / "app/indexing/version.py").read_text().splitlines()[-1] != 'INDEX_FORMAT_VERSION = "4"':
        raise SystemExit("Run from a clean archive of 7a8b1db")
    sys.path.insert(0, str(root))
    start = time.perf_counter()
    from app.core.config import Settings
    from app.core.models import RETRIEVAL_MODE_OPTIONS
    from app.core.runtime import build_runtime
    from app.indexing.embedder import FakeEmbedder
    from app.storage.database import SQLiteIndexStore
    imported = time.perf_counter() - start
    from fixtures.repository import create

    results = {
        "revision": "7a8b1db",
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "modes": RETRIEVAL_MODE_OPTIONS,
        "import_ms": round(imported * 1000, 2),
        "embedder": "FakeEmbedder(8)",
    }
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        settings = Settings(
            _env_file=None, data_dir=base / "data", allowed_roots=[root, base],
            embedding_provider=FakeEmbedder.provider, embedding_model=FakeEmbedder.model,
            embedding_revision=None, embedding_dimension=8,
        )
        runtime = build_runtime(settings, embedder_factory=lambda: FakeEmbedder(dimension=8))
        for fixture, target in (
            ("python", "discount"), ("receiver", "index_repository"),
            ("typescript", "discount"), ("large", "Big"), ("firelens", "SQLiteIndexStore"),
        ):
            repo = root if fixture == "firelens" else create(base / fixture, fixture)
            start = time.perf_counter()
            report = runtime.index_repository(repo)
            first = time.perf_counter()
            runtime.index_repository(repo)
            repeat = time.perf_counter()
            store = SQLiteIndexStore(report.database_path)
            record = store.load_latest_repository(str(repo))
            names = {n.id: n.qualified_name for n in store.load_graph_nodes(record.id)}
            calls = sorted(
                (names[e.source_node_id], names[e.target_node_id], e.start_line)
                for e in store.load_graph_edges(record.id, "calls")
                if fixture != "firelens" or names[e.source_node_id].endswith("FireLensRuntime.index_repository")
            )
            times = []
            for _ in range(30):
                start_query = time.perf_counter()
                answer = runtime.search_code(repo, target, mode="exact")
                times.append((time.perf_counter() - start_query) * 1000)
            results[fixture] = {
                "files": report.file_count, "symbols": report.symbol_count,
                "nodes": report.graph_node_count, "edges": report.graph_edge_count,
                "unresolved": report.unresolved_graph_fact_count, "ambiguous": report.ambiguous_graph_fact_count,
                "selected_calls": calls, "query": target, "exact_hits": len(answer.ranked_results),
                "warnings": answer.warnings, "bytes": Path(report.database_path).stat().st_size,
                "initial_ms": round((first - start) * 1000, 2), "repeat_ms": round((repeat - first) * 1000, 2),
                "warm_exact_p50_ms": round(statistics.median(times), 3),
                "warm_exact_p95_ms": round(sorted(times)[28], 3),
            }
    results["peak_rss_bytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
