"""Compare code-only extraction, directed assembly, CLI and FireLens on fixed files."""

import argparse
import contextlib
import copy
import hashlib
import json
import os
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from graphify.build import build_from_json
from graphify.extract import extract

from app.indexing.graphify_provider import GraphifyProvider
from benchmarks.fixtures.repository import CASES, render


def calls(edges):
    return sorted(
        (
            e.get("_src", e["source"]),
            e.get("_tgt", e["target"]),
            e.get("source_location"),
        )
        for e in edges
        if e.get("relation") == "calls"
    )


def compare(files):
    with tempfile.TemporaryDirectory() as temp:
        root = (Path(temp) / "source").resolve()
        for path, content in files.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        with contextlib.redirect_stdout(sys.stderr):
            raw = extract(
                sorted(root / path for path in files),
                root=root,
                cache_root=Path(temp),
                parallel=False,
            )
        graph = build_from_json(copy.deepcopy(raw), directed=True, root=root)
        assembled = [
            dict(attrs, source=a, target=b) for a, b, attrs in graph.edges(data=True)
        ]
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-m",
                "graphify",
                "update",
                str(root),
                "--no-cluster",
            ],
            cwd=root,
            check=True,
            env={"HOME": temp, "PATH": os.defpath, "GRAPHIFY_MAX_WORKERS": "1"},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=180,
        )
        cli = json.loads((root / "graphify-out/graph.json").read_bytes())
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter()
    batch = GraphifyProvider().extract(files)
    elapsed = time.perf_counter() - start
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    nodes = {node.id: node for node in batch.nodes}
    links = [edge for edge in batch.edges if edge.kind == "calls"]
    normalized = sorted(
        (nodes[e.source].provider_id, nodes[e.target].provider_id, f"L{e.line}")
        for e in links
    )
    return {
        "files": len(files),
        "sha256": hashlib.sha256(
            b"".join(k.encode() + b"\0" + files[k] for k in sorted(files))
        ).hexdigest(),
        "calls": {
            "raw": len(calls(raw["edges"])),
            "assembled": len(calls(assembled)),
            "cli": len(calls(cli.get("edges", cli.get("links", [])))),
            "adapter": len(normalized),
        },
        "raw_matches_cli": calls(raw["edges"])
        == calls(cli.get("edges", cli.get("links", []))),
        "raw_matches_assembly": calls(raw["edges"]) == calls(assembled),
        "raw_matches_adapter": calls(raw["edges"]) == normalized,
        "nodes": len(nodes),
        "edges": len(batch.edges),
        "unresolved": len(batch.unresolved),
        "warnings": batch.diagnostics[:5],
        "selected_calls": sorted(
            (
                nodes[e.source].qualified_name,
                nodes[e.target].qualified_name,
                e.line,
                e.confidence,
            )
            for e in links
            if len(files) < 10
            or nodes[e.source].qualified_name.endswith(
                "FireLensRuntime.index_repository"
            )
        ),
        "wall_ms": round(elapsed * 1000, 2),
        "worker_cpu_ms": round(
            (after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime)
            * 1000,
            2,
        ),
        "child_high_water_bytes": after.ru_maxrss
        * (1 if sys.platform == "darwin" else 1024),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", type=Path, help="Clean 7a8b1db git archive")
    args = parser.parse_args()
    results = {}
    for name, fixture in CASES["fixtures"].items():
        results[name] = compare(
            {path: render(value).encode() for path, value in fixture.items()}
        )
    if args.control:
        results["firelens"] = compare(
            {
                path.relative_to(args.control).as_posix(): path.read_bytes()
                for path in args.control.rglob("*.py")
                if not set(path.relative_to(args.control).parts)
                & {".venv", "build", "dist"}
            }
        )
    print(json.dumps(results, indent=2))
