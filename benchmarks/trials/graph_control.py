"""Isolated, in-memory Graphify control for a single trial worktree."""

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from app.indexing.languages import TEXT_ONLY, language_for
from app.indexing.snapshot import Limits, scan
from benchmarks.arb.corpus import stage

WORKER = Path(__file__).resolve().parents[1] / "arb/control.py"


class GraphifyControl:
    def __init__(self, repository: Path):
        self.root = repository
        self.lock = asyncio.Lock()
        self.digest = None
        self.folder = None
        self.worker = None

    async def close(self):
        if self.worker:
            if self.worker.stdin:
                self.worker.stdin.close()
            try:
                await asyncio.wait_for(self.worker.wait(), timeout=2)
            except TimeoutError:
                self.worker.kill()
                await self.worker.wait()
            self.worker = None
        if self.folder:
            self.folder.cleanup()
            self.folder = None
        self.digest = None

    async def _start(self, snapshot):
        await self.close()
        self.folder = tempfile.TemporaryDirectory(prefix="firelens-control-")
        base = Path(self.folder.name).resolve()
        root = base / "source"
        stage(snapshot, root)
        paths = [
            path
            for path in sorted(snapshot.sources)
            if language_for(path) not in TEXT_ONLY
        ]
        self.worker = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-B",
            WORKER,
            "--interactive",
            cwd=root,
            env={
                "HOME": str(base),
                "TMPDIR": str(base),
                "PATH": os.defpath,
                "GRAPHIFY_MAX_WORKERS": "1",
            },
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=1024 * 1024,
        )
        self.worker.stdin.write(json.dumps(paths).encode() + b"\n")
        self.digest = snapshot.digest

    async def query(self, text, budget):
        async with self.lock:
            try:
                async with asyncio.timeout(180):
                    snapshot = await asyncio.to_thread(scan, self.root, Limits())
                    changed = snapshot.digest != self.digest
                    if changed:
                        await self._start(snapshot)
                    request = json.dumps([text, budget]).encode() + b"\n"
                    self.worker.stdin.write(request)
                    await self.worker.stdin.drain()
                    result = await self.worker.stdout.readline()
                    if not result:
                        raise RuntimeError("Graphify query failed")
                    if changed:
                        current = await asyncio.to_thread(scan, self.root, Limits())
                        if current.digest != self.digest:
                            raise RuntimeError(
                                "Source changed while Graphify was indexing"
                            )
                    return json.loads(result)
            except BaseException:
                await self.close()
                raise
