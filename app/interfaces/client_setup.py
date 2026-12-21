"""Preview and apply a project-local registration, optionally with routing."""

import os
import secrets
import stat
import sys
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from app.indexing.file_io import read_regular_file
from app.interfaces.client_config import config_path, edit
from app.interfaces.client_hooks import edit_routing
from app.interfaces.harnesses import HARNESSES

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

    @property
    def after_mode(self):
        if self.after is None:
            return None
        return 0o600 if self.mode is None else self.mode & 0o777

    def apply(self, *, rollback=False):
        expected = self.before, self.mode
        updated = self.after, self.after_mode
        if rollback:
            expected, updated = updated, expected
        content, permissions = updated
        name = self.relative.name
        create = expected[0] is None and content is not None
        with directory(self.root, self.relative, create=create) as fd:
            if read_config(fd, name) != expected:
                raise ValueError("Configuration changed since preview. Retry.")
            if not self.changed:
                return
            if content is None:
                os.unlink(name, dir_fd=fd)
                return
            temp = f".firelens-{secrets.token_hex(12)}.tmp"
            target = os.open(
                temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd
            )
            try:
                with os.fdopen(target, "wb") as stream:
                    stream.write(content.encode())
                    stream.flush()
                    os.fchmod(stream.fileno(), permissions & 0o777)
                    os.fsync(stream.fileno())
                if create:
                    os.link(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
                else:
                    if read_config(fd, name) != expected:
                        raise ValueError("Configuration changed since preview. Retry.")
                    os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
            finally:
                try:
                    os.unlink(temp, dir_fd=fd)
                except FileNotFoundError:
                    pass


@dataclass(frozen=True)
class AutoPlan:
    first: Change
    second: Change
    routing: str

    @property
    def changed(self):
        return self.first.changed or self.second.changed

    def preview(self):
        note = {
            "hook": "Prompt routing requires the client to trust the project hook.",
            "extension": "Prompt routing requires a trusted project extension.",
            "rule": "Static project rule fallback. No per-prompt routing.",
        }[self.routing]
        return "\n".join([note, self.first.preview(), self.second.preview()])

    def apply(self):
        if self.first.relative == self.second.relative:
            # Gemini stores the server and the hook in one settings file.
            replace(self.first, after=self.second.after).apply()
            return
        self.first.apply()
        try:
            self.second.apply()
        except (Exception, KeyboardInterrupt):
            if self.first.changed:
                self.first.apply(rollback=True)
            raise


def plan(root: Path, client: str, action: str, *, mode=None, executable=None):
    sibling = Path(sys.executable).with_name("firelens-mcp")
    command = executable or (str(sibling) if sibling.is_file() else "firelens-mcp")
    if executable and not Path(executable).is_absolute():
        raise ValueError("Use an absolute path to the FireLens MCP executable")
    if action not in {"install", "uninstall"}:
        raise ValueError("Expected install or uninstall")
    auto = mode == "auto"
    install = action == "install"
    spec = HARNESSES[client]
    registration = config_path(root, client, mode)
    # Install routing last. Reverse the exact sequence on removal.
    steps = [False, True] if auto else [False]
    if not install:
        steps.reverse()
    changes = []
    for routing in steps:
        relative = Path(spec.routing_file) if routing else registration
        if changes and changes[0].relative == relative:
            old, permissions = changes[0].after, changes[0].after_mode
        else:
            with directory(root, relative) as fd:
                old, permissions = read_config(fd, relative.name)
        if routing:
            cli = str(Path(command).with_name("firelens"))
            new = edit_routing(old, client, cli, install)
        else:
            new = edit(old, root, relative, client, command, install, auto=auto)
        if new is not None and len(new.encode()) > MAX_CONFIG_BYTES:
            raise ValueError("Edited configuration exceeds the 2 MiB limit")
        changes.append(Change(root, relative, old, new, permissions))
    if auto:
        return AutoPlan(changes[0], changes[1], spec.routing)
    return changes[0]
