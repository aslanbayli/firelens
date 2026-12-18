"""Temporary local repositories shared by the structural and protocol checks."""

import json
import os
import subprocess
from pathlib import Path

from .materialize import render

CASES = json.loads(Path(__file__).with_name("cases.json").read_text(encoding="utf-8"))
SCENARIOS = {case["id"]: case for case in CASES["scenarios"]}


def git(root: Path, *args: str) -> str:
    # Fixture initialization must not inherit an enclosing Git worktree,
    # filters, hooks or the operator's signing configuration.
    env = {
        "PATH": os.defpath,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "",
        "GIT_NO_LAZY_FETCH": "1",
    }
    return subprocess.check_output(
        [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "commit.gpgSign=false",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            *args,
        ],
        cwd=root,
        text=True,
        env=env,
    ).strip()


def create(root: Path, fixture: str) -> Path:
    root.mkdir()
    for name, value in CASES["fixtures"][fixture].items():
        path = root / name
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("Invalid fixture path")
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(render(value), encoding="utf-8", newline="")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "--all")
    git(root, "commit", "-qm", "test: initialize retrieval fixture")
    return root.resolve()


def mutate(root: Path, step: dict) -> None:
    for name, text in step.get("write", {}).items():
        (root / name).write_text(text, encoding="utf-8")
    for name in step.get("remove", []):
        (root / name).unlink()
    if "stage" in step:
        git(root, "add", "--", *step["stage"])
