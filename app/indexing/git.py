"""Read local Git metadata and raw objects without running repository helpers."""

import os
import re
import selectors
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from app.core.cancellation import CancellationCallback, raise_if_cancelled
from app.indexing.file_io import read_beneath


class GitUnavailable(RuntimeError):
    """There is no safe, complete local Git view for this request."""


def object_id(value: bytes) -> bool:
    return re.fullmatch(rb"[0-9a-f]{40}(?:[0-9a-f]{24})?", value) is not None


class GitRepository:
    def __init__(self, root: Path, cancel: CancellationCallback | None = None):
        self.root = root
        self.cancel = cancel
        self.git = shutil.which("git", path=os.defpath)
        marker = root / ".git"
        if not self.git or marker.is_symlink() or not marker.exists():
            raise GitUnavailable("No local Git repository")
        if not marker.is_dir():
            self._verify_pointer()
        top = self.run("rev-parse", "--show-toplevel").removesuffix(b"\n")
        if os.fsdecode(top) != str(root):
            raise GitUnavailable("Expected the root of a Git worktree")

    def _verify_pointer(self):
        """Require an external Git directory to identify this worktree in return."""
        marker = self.root / ".git"
        try:
            _, pointer = read_beneath(self.root, Path(".git"), byte_limit=8193)
            if len(pointer) > 8192 or not pointer.startswith(b"gitdir: "):
                raise GitUnavailable("Invalid worktree pointer")
            target = os.fsdecode(pointer[8:].rstrip(b"\r\n"))
            directory = (self.root / target).resolve(strict=True)
            if not directory.is_dir():
                raise GitUnavailable("Missing Git directory")
            if directory.is_relative_to(self.root):
                return
            if directory.parent.name == "worktrees":
                _, link = read_beneath(directory, Path("gitdir"), byte_limit=8193)
                backlink = directory / os.fsdecode(link.rstrip(b"\r\n"))
                if len(link) <= 8192 and backlink.resolve(strict=True) == marker:
                    return
            elif "modules" in directory.parts:
                # A normal submodule records core.worktree relative to its gitdir.
                worktree = self.run(
                    "config", "--local", "--no-includes", "--get", "core.worktree"
                )
                path = directory / os.fsdecode(worktree.removesuffix(b"\n"))
                if path.resolve(strict=True) == self.root:
                    return
        except (OSError, ValueError) as exc:
            raise GitUnavailable("Cannot verify the Git directory") from exc
        raise GitUnavailable("The Git directory does not belong to this worktree")

    def run(
        self,
        *args: str,
        data: bytes = b"",
        limit: int = 65536,
        allow_missing: bool = False,
    ) -> bytes:
        """Bound input, time and output. Never pass a user path as an option."""
        raise_if_cancelled(self.cancel)
        command = [
            self.git,
            "--no-pager",
            "--no-replace-objects",
            "-c",
            "core.fsmonitor=false",
            "-c",
            f"core.hooksPath={os.devnull}",
            "-c",
            "credential.helper=",
            "-c",
            "protocol.allow=never",
            "-c",
            "submodule.recurse=false",
            "-c",
            "core.quotePath=false",
            *args,
        ]
        env = {
            "PATH": os.defpath,
            "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_ALLOW_PROTOCOL": "",
            "GIT_ATTR_NOSYSTEM": "1",
        }
        deadline = time.monotonic() + 30
        output = bytearray()
        with tempfile.TemporaryFile() as incoming:
            incoming.write(data)
            incoming.seek(0)
            with (
                subprocess.Popen(
                    command,
                    cwd=self.root,
                    env=env,
                    stdin=incoming,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                ) as process,
                selectors.DefaultSelector() as selector,
            ):
                try:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    while True:
                        raise_if_cancelled(self.cancel)
                        if time.monotonic() > deadline:
                            raise GitUnavailable("Local Git command timed out")
                        if not selector.select(0.05):
                            continue
                        chunk = os.read(process.stdout.fileno(), 65536)
                        if not chunk:
                            break
                        output.extend(chunk)
                        if len(output) > limit:
                            raise GitUnavailable(
                                "Git output exceeds the configured limit"
                            )
                    process.wait(timeout=max(0.1, deadline - time.monotonic()))
                except subprocess.TimeoutExpired as exc:
                    raise GitUnavailable("Local Git command timed out") from exc
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait()
        if process.returncode == 1 and allow_missing:
            return b""
        if process.returncode:
            raise GitUnavailable("Local Git history is unavailable")
        return bytes(output)

    def head(self) -> str:
        value = self.run(
            "rev-parse", "--verify", "--quiet", "HEAD", allow_missing=True
        ).strip()
        if not value:
            # An unborn branch has an empty baseline. A missing detached
            # commit is an error and must never look like an initial import.
            self.run("symbolic-ref", "--quiet", "HEAD")
            return ""
        if not object_id(value):
            raise GitUnavailable("Invalid HEAD")
        return value.decode("ascii")

    def identity(self) -> tuple[str, str]:
        branch = self.run("symbolic-ref", "--quiet", "HEAD", allow_missing=True)
        return branch.decode("utf-8", "replace").strip(), self.head()

    def blobs(
        self, objects: set[bytes], file_limit: int, total_limit: int
    ) -> dict[bytes, bytes]:
        """Fetch only size-checked ordinary blobs, with no checkout or conversion."""
        if not objects:
            return {}
        ordered = sorted(objects)
        if not all(object_id(oid) for oid in ordered):
            raise GitUnavailable("Invalid Git object")
        sizes = self.run(
            "cat-file",
            "--batch-check",
            data=b"\n".join(ordered) + b"\n",
            limit=128 * len(ordered),
        ).splitlines()
        if len(sizes) != len(ordered):
            raise GitUnavailable("Incomplete Git object list")
        wanted = {}
        total = 0
        for oid, row in zip(ordered, sizes):
            fields = row.split()
            if (
                len(fields) != 3
                or fields[:2] != [oid, b"blob"]
                or not fields[2].isdigit()
            ):
                raise GitUnavailable("Missing local blob")
            size = int(fields[2])
            if size > file_limit:
                continue
            total += size
            if total > total_limit:
                raise GitUnavailable("Git snapshot exceeds the configured byte limit")
            wanted[oid] = size
        if not wanted:
            return {}
        raw = self.run(
            "cat-file",
            "--batch",
            data=b"\n".join(wanted) + b"\n",
            limit=total + 128 * len(wanted),
        )
        offset = 0
        result = {}
        for oid, size in wanted.items():
            raise_if_cancelled(self.cancel)
            header = oid + b" blob " + str(size).encode() + b"\n"
            if not raw.startswith(header, offset):
                raise GitUnavailable("Unexpected Git object")
            offset += len(header)
            result[oid] = raw[offset : offset + size]
            offset += size
            if raw[offset : offset + 1] != b"\n":
                raise GitUnavailable("Truncated Git object")
            offset += 1
        return result
