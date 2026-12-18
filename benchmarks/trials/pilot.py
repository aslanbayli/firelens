"""Prepare one predeclared pilot task locally. Never launch a model or run project code."""

import hashlib
import json
from pathlib import Path

from benchmarks.fixtures.reference import BASE, write_reference
from benchmarks.fixtures.repository import git
from benchmarks.public_examples import MANIFEST, examples

TASKS = MANIFEST.with_name("pilot.json")
ROOT = TASKS.parents[2]


def manifest():
    tasks = json.loads(TASKS.read_text())
    projects = json.loads(MANIFEST.read_text())
    rows = []
    for task in tasks:
        source = task["source"]
        if source == "firelens":
            repository, commit, language = "aslanbayli/firelens", BASE, "python"
        else:
            project = projects[source]
            repository, commit, language = project["repo"], project["commit"], source
        # Keep instructions and answers separate from the exported run records.
        digest = hashlib.sha256(json.dumps(task, sort_keys=True).encode())
        if task["task_id"] == "share-contract":
            digest.update(TASKS.with_name("twofer_test.go.txt").read_bytes())
        rows.append(
            dict(
                task_id=task["task_id"],
                task_family=task["task_family"],
                repository=repository,
                commit=commit,
                language=language,
                oracle=digest.hexdigest(),
            )
        )
    return rows


def prepare(task_id: str, directory: Path, cache: Path | None = None):
    by_id = {task["task_id"]: task for task in json.loads(TASKS.read_text())}
    if task_id not in by_id:
        raise ValueError("Unknown pilot task")
    source = by_id[task_id]["source"]
    root = directory.resolve()
    if root.is_relative_to(ROOT) or directory.is_symlink() or root.exists():
        raise ValueError("Choose a new directory outside the FireLens checkout")
    if source == "firelens":
        write_reference(root)
    else:
        if cache is None:
            raise ValueError("Supply the verified public file cache")
        ((_, files),) = examples(cache, only=source)
        root.mkdir()
        for name, content in files.items():
            if ".meta" in Path(name).parts:
                continue
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "--all")
    git(root, "commit", "-qm", "test: initialize pinned pilot subset")
    if task_id == "zero-limit":
        path = root / "app/indexing/file_io.py"
        text = path.read_text()
        path.write_text(text.replace("if byte_limit < 0:", "if byte_limit <= 0:"))
        git(root, "add", "--", "app/indexing/file_io.py")
        path.write_text(text.replace("must not be negative", "must be nonnegative"))
    elif task_id == "parser-removal":
        git(root, "rm", "-q", "--", "app/indexing/parser.py")
    return root
