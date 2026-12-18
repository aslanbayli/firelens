"""Run the Go pilot oracle in an already available, isolated container."""

import argparse
import hashlib
import json
import secrets
import subprocess
import tempfile
from pathlib import Path

from app.indexing.file_io import read_beneath
from benchmarks.public_examples import MANIFEST
from benchmarks.trials.pilot import TASKS

IMAGE = "golang:1.26.2-alpine@sha256:f85330846cde1e57ca9ec309382da3b8e6ae3ab943d2739500e08c86393a21b1"


def stage(root, output):
    """Accept changes to the one production file. Stage only known ordinary files."""
    files = json.loads(MANIFEST.read_text())["go"]["blobs"]
    expected = {name for name in files if not name.startswith(".meta/")}
    if {item.name for item in root.iterdir()} - {".git"} != expected:
        raise ValueError("Unexpected files in the Go pilot project")
    for name in expected:
        info, body = read_beneath(root, Path(name), byte_limit=65537)
        oid = hashlib.sha1(b"blob %d\0" % len(body) + body, usedforsecurity=False)
        if len(body) > 65536 or info.st_nlink != 1:
            raise ValueError("Invalid pilot source")
        if name != "two_fer.go" and files[name] != oid.hexdigest():
            raise ValueError("The supplied tests changed")
        (output / name).write_bytes(body)
    (output / "unseen_test.go").write_bytes(
        TASKS.with_name("twofer_test.go.txt").read_bytes()
    )


def check(root):
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp).resolve() / "source"
        source.mkdir()
        stage(root, source)
        source.chmod(0o755)
        for file in source.iterdir():
            file.chmod(0o444)
        name = "firelens-go-" + secrets.token_hex(12)
        command = [
            "docker",
            "run",
            "--pull=never",
            "--rm",
            "--name",
            name,
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=256",
            "--cpus=2",
            "--memory=1g",
            "--user=65534:65534",
            "--tmpfs",
            "/tmp:rw,exec,mode=1777,size=512m",
            "--mount",
            f"type=bind,source={source},target=/src,readonly",
            "-w",
            "/src",
            "-e",
            "HOME=/tmp",
            "-e",
            "GOTOOLCHAIN=local",
            "-e",
            "GOPROXY=off",
            "-e",
            "GO111MODULE=off",
            "-e",
            "CGO_ENABLED=0",
            IMAGE,
            "go",
            "test",
            "-timeout=20s",
            "-count=1",
            ".",
        ]
        try:
            result = subprocess.run(
                command,
                timeout=120,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
            )
        except BaseException:
            subprocess.run(
                ["docker", "rm", "-f", name], capture_output=True, timeout=15
            )
            raise
        if result.returncode not in (0, 1):
            raise RuntimeError(
                "Check the container engine and pinned image before scoring"
            )
        return result.returncode == 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    options = parser.parse_args()
    passed = check(options.directory.resolve(strict=True))
    print("Passed" if passed else "Failed")
    raise SystemExit(0 if passed else 1)
