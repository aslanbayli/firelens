"""Offline evaluation only. The FireLens runtime does not import this module."""

import json
import subprocess
from pathlib import Path


class Meter:
    def __init__(self, directory: Path):
        self.directory = directory.resolve()

    def __enter__(self):
        self.child = subprocess.Popen(
            ["node", str(Path(__file__).with_name("count.cjs")), str(self.directory)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        return self

    def __exit__(self, *exc):
        self.child.stdin.close()
        try:
            self.child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait()
        self.child.stdout.close()

    def pack(self, text: str, budget: int | None = None) -> tuple[str, int]:
        self.child.stdin.write(json.dumps({"text": text, "budget": budget}) + "\n")
        self.child.stdin.flush()
        output = self.child.stdout.readline()
        if not output:
            raise RuntimeError(
                "Install the benchmark tokenizer in the indicated external directory"
            )
        result = json.loads(output)
        return result.get("text", text), result["tokens"]

    def count(self, text: str) -> int:
        return self.pack(text)[1]
