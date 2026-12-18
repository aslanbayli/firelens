"""Check installed CLI receipt isolation under simultaneous Git worktree requests."""

import argparse
import json
import os
import platform
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmarks.fixtures.repository import create, git


def request(executable, root, phase, parent, reference):
    args = [executable, "context", "--reuse", "--detail", "implementation", "--json"]
    if reference:
        args.extend(["--ref", reference])
    else:
        args.extend(["--symbol", "pricing.discount"])
    if parent:
        args.extend(["--delta-from", parent])
    env = {
        "HOME": str(root.parent),
        "PATH": os.defpath,
        "FIRELENS_DATA_DIR": str(root.parent / "data"),
    }
    # A concurrent refresh can close reader admission. Record every such
    # response and only retry if it contained no evidence or receipt.
    for retries in range(5):
        output = subprocess.check_output(args, env=env, cwd=root, timeout=90)
        response = json.loads(output)
        if response["status"] != "unavailable":
            return response, retries
        if response.get("items") or response.get("receipt"):
            raise AssertionError(f"{phase} returned evidence on an unavailable index")
        if retries < 4:
            time.sleep(0.1 * (retries + 1))
    raise AssertionError(f"{phase} did not recover after four retries")


def verify(response, phase, expected, unchanged):
    if phase == "foreign_ref":
        if response["status"] != "stale" or response.get("items"):
            raise AssertionError("A foreign worktree reference resolved")
        return
    if response["status"] != "ok" or not response.get("receipt"):
        raise AssertionError(f"{phase} did not produce a usable response")
    (item,) = response["items"]
    if not item.get("ref") or item["name"] != "pricing.discount":
        raise AssertionError(f"{phase} returned the wrong declaration")
    if unchanged:
        if not item.get("unchanged") or "source" in item:
            raise AssertionError(f"{phase} failed to reuse unchanged evidence")
    elif item.get("unchanged") or item.get("source") != expected:
        raise AssertionError(f"{phase} suppressed or substituted requested evidence")


def run(executable: Path, base: Path, workers: int):
    original = create(base / "original", "python")
    linked = base / "linked worktree"
    git(original, "worktree", "add", "-q", "-b", "other", str(linked))
    paired = {original: linked, linked: original}
    roots = [original, linked] * (workers // 2)
    parents, references, counts = {}, {}, {}
    receipts = set()
    initial = (original / "pricing.py").read_text().rstrip()
    expected = {original: initial, linked: initial}

    with ThreadPoolExecutor(max_workers=workers) as pool:
        # Identical bodies on both branches ensure that content matching alone
        # cannot make the foreign receipt check pass.
        for phase in (
            "first",
            "full",
            "delta",
            "foreign_parent",
            "foreign_ref",
            "force",
            "edit",
            "reopen_after_edit",
        ):
            if phase == "edit":
                expected[original] = initial.replace("total - 5", "total - 4")
                (original / "pricing.py").write_text(expected[original] + "\n")
            jobs = []
            for root in roots:
                parent, ref = None, None
                if phase not in {"first", "full", "foreign_ref"}:
                    parent = parents[
                        paired[root] if phase == "foreign_parent" else root
                    ]
                if phase == "foreign_ref":
                    ref = references[paired[root]]
                elif phase in {"force", "reopen_after_edit"}:
                    ref = references[root]
                jobs.append(pool.submit(request, executable, root, phase, parent, ref))
            unavailable = 0
            for root, job in zip(roots, jobs, strict=True):
                response, retries = job.result()
                unavailable += retries
                unchanged = phase == "delta" or (phase == "edit" and root == linked)
                verify(response, phase, expected[root], unchanged)
                if phase == "first":
                    parents[root] = response["receipt"]
                    references[root] = response["items"][0]["ref"]
                if receipt := response.get("receipt"):
                    if receipt in receipts:
                        raise AssertionError("Receipt was shared between responses")
                    receipts.add(receipt)
            counts[phase] = {"verified": workers, "unavailable": unavailable}
    original_changes = git(original, "status", "--porcelain")
    linked_changes = git(linked, "status", "--porcelain")
    if original_changes != "M pricing.py" or linked_changes:
        raise AssertionError("Unexpected worktree changes")
    return {
        "platform": platform.platform(),
        "workers": workers,
        "worktrees": 2,
        "scope": "Installed CLI processes, shared cache and separate worktrees. Counts include every unavailable response before retry.",
        "phases": counts,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firelens", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=(2, 4, 8, 16), default=8)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        executable = args.firelens.resolve(strict=True)
        results = run(executable, Path(directory).resolve(), args.workers)
        print(json.dumps(results, indent=2))
