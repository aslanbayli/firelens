"""Preview and apply one project-local FireLens registration at a time."""

import os
import secrets
import stat
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from app.indexing.file_io import read_regular_file
from app.interfaces.client_config import config_path, edit

MAX_CONFIG_BYTES = 2 * 1024 * 1024


@contextmanager
def directory(root, relative, *, create=False):
    """Open project directories by descriptor and never follow a link."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for part in relative.parent.parts:
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if create:
                    raise
                yield None
                return
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def read_config(fd, name):
    if fd is None:
        return None, None
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None, None
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or info.st_uid != os.getuid()
    ):
        raise ValueError("Client configuration must be an owned, unlinked regular file")
    status, content = read_regular_file(
        name, byte_limit=MAX_CONFIG_BYTES + 1, directory=fd
    )
    if not os.path.samestat(status, info) or len(content) > MAX_CONFIG_BYTES:
        raise ValueError("Configuration changed or exceeds the 2 MiB limit")
    return content.decode(), stat.S_IMODE(status.st_mode)


@dataclass(frozen=True)
class Change:
    root: Path
    relative: Path
    before: str | None
    after: str | None
    mode: int | None

    @property
    def changed(self):
        return self.before != self.after

    def preview(self):
        if not self.changed:
            return f"{self.relative} is unchanged."
        # Exact insertion or removal. A normal line diff could print unrelated
        # credentials from a single-line JSON file.
        add = len(self.after or "") > len(self.before or "")
        short, long = (
            (self.before or "", self.after or "")
            if add
            else (self.after or "", self.before or "")
        )
        pos = 0
        while pos < len(short) and short[pos] == long[pos]:
            pos += 1
        end = pos + len(long) - len(short)
        if long[:pos] + long[end:] != short:
            raise ValueError("Refusing an edit that would rewrite other settings")
        fragment = long[pos:end]
        operation = (
            "create"
            if self.before is None
            else "delete"
            if self.after is None
            else "edit"
        )
        sign = "+" if add else "-"
        header = f"@@ {operation} {self.relative} at byte {len(short[:pos].encode())}, {sign}{len(fragment.encode())} bytes @@"
        return header + "\n" + "\n".join(sign + line for line in fragment.splitlines())

    def apply(self):
        if not self.changed:
            return
        name = self.relative.name
        with directory(self.root, self.relative, create=self.before is None) as fd:
            if fd is None or read_config(fd, name) != (self.before, self.mode):
                raise ValueError("Configuration changed since preview. Retry.")
            if self.after is None:
                os.unlink(name, dir_fd=fd)
                return
            temp = f".firelens-{secrets.token_hex(12)}.tmp"
            target = os.open(
                temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd
            )
            try:
                with os.fdopen(target, "wb") as stream:
                    stream.write(self.after.encode())
                    stream.flush()
                    if self.mode is not None:
                        os.fchmod(stream.fileno(), self.mode & 0o777)
                    os.fsync(stream.fileno())
                if self.before is None:
                    os.link(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
                else:
                    if read_config(fd, name) != (self.before, self.mode):
                        raise ValueError("Configuration changed since preview. Retry.")
                    os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
            finally:
                try:
                    os.unlink(temp, dir_fd=fd)
                except FileNotFoundError:
                    pass


def plan(root: Path, client: str, action: str, *, mode=None, executable=None):
    relative = config_path(root, client, mode)
    sibling = Path(sys.executable).with_name("firelens-mcp")
    command = executable or (str(sibling) if sibling.is_file() else "firelens-mcp")
    if executable and not Path(executable).is_absolute():
        raise ValueError("Use an absolute path to the FireLens MCP executable")
    if action not in {"install", "uninstall"}:
        raise ValueError("Expected install or uninstall")
    with directory(root, relative) as fd:
        old, permissions = read_config(fd, relative.name)
    new = edit(old, root, relative, client, command, action == "install")
    if new is not None and len(new.encode()) > MAX_CONFIG_BYTES:
        raise ValueError("Edited configuration exceeds the 2 MiB limit")
    return Change(root, relative, old, new, permissions)
