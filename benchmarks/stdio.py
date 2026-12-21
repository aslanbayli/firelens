"""Exercise a real stdio server as a client with no model connection."""

import json
import os
import selectors
import subprocess
import sys
from contextlib import closing
from pathlib import Path


def context_flags(request):
    """Encode the same context request for the command-line transport."""
    flags = []
    for name, value in request.items():
        if value is None or value is False:
            continue
        flags.append("--" + name.replace("_", "-"))
        if name == "queries":
            flags.extend(value)
        elif value is not True:
            flags.append(",".join(value) if isinstance(value, list) else str(value))
    return flags


class StdioClient:
    def __init__(self, command, env, *, cwd=None):
        self.server = subprocess.Popen(
            command,
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            text=True,
        )
        try:
            self._initialize()
        except BaseException:
            self.close()
            raise

    def _initialize(self):
        self.sequence = 0
        self.initialized = self.rpc(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "structural-fixture", "version": "1"},
            },
        )
        self.rpc("notifications/initialized", {}, notification=True)

    def rpc(self, method, params, notification=False):
        request = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            self.sequence += 1
            request["id"] = self.sequence
        self.server.stdin.write(json.dumps(request) + "\n")
        self.server.stdin.flush()
        if notification:
            return None
        with selectors.DefaultSelector() as selector:
            selector.register(self.server.stdout, selectors.EVENT_READ)
            if not selector.select(30):
                raise TimeoutError("MCP did not answer")
        line = self.server.stdout.readline()
        result = json.loads(line)
        if result.get("id") != self.sequence or "result" not in result:
            raise AssertionError(result)
        return result["result"]

    def close(self):
        try:
            self.server.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.server.kill()
            self.server.wait()
        self.server.stdout.close()

    def mcp(self, root, request):
        return self.rpc(
            "tools/call",
            {
                "name": "firelens_context",
                "arguments": dict(request, repository=str(root)),
            },
        )


def trial_client(arm: str, root: Path, base: Path, **env):
    """Connect to the same isolated, single-arm surface used in a trial."""
    server = Path(__file__).resolve().parent / "trials/surface.py"
    return closing(
        StdioClient(
            [
                sys.executable,
                "-I",
                "-B",
                str(server),
                arm,
                "--repository",
                str(root),
                "--data",
                str(base / arm),
            ],
            {"PATH": os.defpath, "HOME": str(base), "TMPDIR": str(base), **env},
            cwd=root,
        )
    )
