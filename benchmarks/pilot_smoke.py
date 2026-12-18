"""Compare installed CLI and MCP evidence on the pinned pilot. No agent runs."""

import argparse
import json
import os
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

from app.core.context import estimate
from benchmarks.stdio import StdioClient, context_flags
from benchmarks.trials.pilot import manifest, prepare

# These are fixed diagnostic lookups. Only request arguments reach the retriever.
# Each check requires fragments of cited evidence, not an answer to the task.
LOOKUPS = {
    "file-limit": [
        (
            dict(at="app/indexing/file_io.py:15", detail="excerpt"),
            ["if byte_limit < 0:", "raise ValueError"],
        ),
    ],
    "index-delegation": [
        (
            dict(
                symbol="FireLensRuntime.index_repository",
                include=["definition", "callees"],
            ),
            [
                "callee app/indexing/service.py:145",
                "at app/core/runtime.py:69 inferred",
            ],
        ),
    ],
    "sqlite-column": [
        (
            dict(symbol="SQLiteIndexStore._ensure_column", task="refactor"),
            [
                "caller app/storage/database.py:474",
                "test tests/test_retrieval_core.py:383",
                "SQLiteIndexStore.initialize →",
            ],
        ),
    ],
    "large-result": [
        (
            dict(at="app/search/service.py:886", task="debug"),
            ["SearchService._bound_snippets", "caller app/search/service.py:270"],
        ),
    ],
    "zero-limit": [
        (
            dict(diff="staged"),
            ["staged change app/indexing/file_io.py", "+    if byte_limit <= 0:"],
        ),
    ],
    "parser-removal": [
        (
            dict(diff="staged", include=["changes", "callers", "tests"]),
            [
                "HEAD change app/indexing/parser.py:11",
                "HEAD test tests/test_indexing_basics.py:23",
                "parse_symbols deleted",
            ],
        ),
    ],
    "template-login": [
        (dict(symbol="oauth_token_refresh_handler"), ["no_match"]),
    ],
    "share-contract": [
        (
            dict(symbol="ShareWith", task="test"),
            ["func ShareWith(name string) string", "test two_fer_test.go:5"],
        ),
    ],
    "explicit-reread": [
        (
            dict(symbol="twofer", task="test", detail="location"),
            ["test src/test/java/TwoferTest.java:17", "noNameGiven"],
        ),
        (
            dict(symbol="twofer", task="test", detail="implementation"),
            ["UnsupportedOperationException", "@Disabled", "noNameGiven"],
        ),
    ],
    "resume-rust": [
        (
            dict(symbol="twofer", task="test"),
            ["test tests/two_fer.rs:3", "empty_string"],
        ),
        (
            dict(symbol="twofer", task="test", detail="implementation"),
            ["todo!", "empty_string", "#[ignore]"],
        ),
    ],
    "optional-name": [
        (
            dict(symbol="twoFer", task="test"),
            [
                "export function twoFer(): string",
                "test two-fer.test.ts:5",
                "caller two-fer.test.ts:12",
                "caller two-fer.test.ts:17",
            ],
        ),
    ],
    "component-entry": [
        (
            dict(at="src/main.jsx:4", task="understand"),
            ["<App", "import src/App.jsx:7", "at src/main.jsx:4 explicit"],
        ),
        (dict(at="src/App.jsx:8", detail="excerpt"), ["useState(0)"]),
    ],
}


def compare(executable, root, env, request, required):
    command = [executable, "context", *context_flags(request)]
    cli = subprocess.run(
        command,
        cwd=root,
        env=env,
        text=True,
        capture_output=True,
        check=True,
        timeout=120,
    )
    # A new process per lookup also exercises recovery after a context reset.
    server = executable.with_name("firelens-mcp")
    with closing(StdioClient([server], env, cwd=root)) as client:
        reply = client.mcp(root, request)
    if (
        reply.get("isError")
        or "structuredContent" in reply
        or len(reply["content"]) != 1
    ):
        raise AssertionError("Expected a single visible MCP result")
    text = reply["content"][0]["text"]
    if cli.stdout != text + "\n" or estimate(cli.stdout) > request["budget"]:
        raise AssertionError("Transports differ or the result exceeded its budget")
    for fragment in required:
        if fragment not in text:
            raise AssertionError(f"Missing evidence for {root.name}: {fragment}")
    if request.get("diff") and "must be nonnegative" in text:
        raise AssertionError("Unstaged content entered a staged review")
    return dict(bytes=len(cli.stdout.encode()), estimated_tokens=estimate(cli.stdout))


def run(executable, cache):
    if set(LOOKUPS) != {task["task_id"] for task in manifest()}:
        raise ValueError("The pilot manifest and diagnostic requests differ")
    observations = {}
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        projects = home / "projects"
        projects.mkdir()
        for task, lookups in LOOKUPS.items():
            root = prepare(task, projects / task, cache)
            env = dict(
                HOME=str(home),
                PATH=os.defpath,
                FIRELENS_DATA_DIR=str(home / "data"),
                FIRELENS_ALLOWED_ROOTS=str(root),
            )
            observations[task] = [
                compare(executable, root, env, dict(request, budget=1600), required)
                for request, required in lookups
            ]
    return {
        "scope": "Scripted CLI/MCP parity and evidence checks only",
        "budget": 1600,
        "observations": observations,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firelens", type=Path, required=True)
    parser.add_argument("--public-cache", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(run(args.firelens.resolve(strict=True), args.public_cache), indent=2)
    )


if __name__ == "__main__":
    main()
