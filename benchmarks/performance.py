"""Deterministic 1,000-file timing with full content reconciliation on every query."""

import argparse
import hashlib
import json
import math
import os
import platform
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from benchmarks.stdio import StdioClient


def corpus(root, *, mixed=False):
    digest = hashlib.sha256()
    size = 0
    if mixed:
        root.mkdir(exist_ok=True)
        patterns = "".join(f"**/cache_{i}/*\n*.tmp{i}\n" for i in range(75))
        (root / ".gitignore").write_text(
            patterns + "*.generated.ts\n!keep.generated.ts\n"
        )
    for number in range(50):
        package = f"pkg_{number:03}"
        items = {
            "pricing.py": "def discount(total):\n    return total - 5\n",
            "checkout.py": f"from {package}.pricing import discount\n\ndef checkout(total):\n    return discount(total)\n",
            "tests/test_checkout.py": f"from {package}.checkout import checkout\n\n\ndef test_total():\n    assert checkout(20) == 15\n",
        }
        for i in range(17):
            if mixed and i < 4:
                items[f"handler_{i}.ts"] = (
                    f"export function cost{i}(n: number) {{ return n + {i} }}\n"
                )
                continue
            if mixed and i == 4:
                items["guide.md"] = (
                    "# Checkout\nDiscounts use the pricing policy.\n" * 150
                )
                continue
            items[f"rules_{i:02}.py"] = (
                f'"""Local calculation {number}, rule {i}. Cost in whole units."""\n\n'
                f"def rule_{i}(units: int, scale: int = 1) -> int:\n"
                "    if units < 0:\n"
                "        raise ValueError('negative quantity')\n"
                f"    return units * scale + {number + i}\n\n"
                "def quote(count: int) -> int:\n"
                f"    return rule_{i}(count, scale=3)\n"
            )
        for name, content in sorted(items.items()):
            path = root / package / name
            path.parent.mkdir(parents=True, exist_ok=True)
            body = content.encode()
            path.write_bytes(body)
            digest.update(path.relative_to(root).as_posix().encode() + b"\0" + body)
            size += len(body)
        if mixed:
            folder = root / package
            (folder / ".gitignore").write_text("*.md\n!guide.md\n/data/\n")
            (folder / "discard.generated.ts").write_text("ignored\n")
            (folder / "discard.md").write_text("ignored\n")
    return digest.hexdigest(), size


def stats(values):
    return {
        "p50_ms": round(statistics.median(values), 3),
        "p95_ms": round(sorted(values)[math.ceil(len(values) * 0.95) - 1], 3),
        "samples_ms": [round(v, 3) for v in values],
    }


def elapsed(start):
    return (time.perf_counter() - start) * 1000


def subject(root, data, count):
    start = time.perf_counter()
    from unittest.mock import patch

    from app.core.config import Settings
    from app.core.context import ContextRequest
    from app.core.runtime import build_runtime
    from app.indexing.graphify_provider import VERSION
    from app.indexing.snapshot import scan

    runtime = build_runtime(Settings(data_dir=data, allowed_roots=[root], reuse=False))
    request = ContextRequest(
        symbol="pkg_000.pricing.discount", task="refactor", budget=1600
    )
    startup = elapsed(start)
    start = time.perf_counter()
    initial = runtime.index_repository(root)
    cold = elapsed(start)
    result = runtime.context(request)
    example = result.render()
    first = elapsed(start)
    if "caller pkg_000/checkout.py:4" not in example or "test_total" not in example:
        raise AssertionError("Unexpected evidence on timed fixture")
    start = time.perf_counter()
    repeat = runtime.index_repository(root)
    unchanged = elapsed(start)
    if repeat.refreshed or initial.file_count != 1000:
        raise AssertionError("Unexpected rebuild or corpus size")
    path = root / "pkg_000" / "pricing.py"
    path.write_text("def discount(total):\n    return total - 4\n")
    start = time.perf_counter()
    edited = runtime.index_repository(root)
    edit = elapsed(start)
    if edited.changed_file_count != 1:
        raise AssertionError("Mutation not detected")
    for _ in range(3):
        runtime.context(request)
    full = []
    freshness = []

    def timed_scan(*args, **kwargs):
        started = time.perf_counter()
        snapshot = scan(*args, **kwargs)
        freshness.append(elapsed(started))
        return snapshot

    with patch("app.indexing.service.scan", timed_scan):
        for _ in range(count):
            start = time.perf_counter()
            answer = runtime.context(request).render()
            full.append(elapsed(start))
            if answer != example:
                raise AssertionError(
                    "The signature, path or evidence changed unexpectedly"
                )
    if len(freshness) != count:
        raise AssertionError("Each request must reconcile its manifest")
    measure = lambda who: (
        resource.getrusage(who).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    )
    return {
        "files": initial.file_count,
        "symbols": initial.symbol_count,
        "edges": initial.graph_edge_count,
        "graphifyy": VERSION,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "imports_and_runtime_ms": round(startup, 3),
        "initial_index_ms": round(cold, 3),
        "first_index_and_context_ms": round(first, 3),
        "repeat_index_ms": round(unchanged, 3),
        "one_file_refresh_ms": round(edit, 3),
        "reused_ast_count": edited.reused_ast_count,
        "index_bytes": Path(edited.database_path).stat().st_size,
        "context_bytes": len(example.encode()) + 1,
        "budget": request.budget,
        "warmups": 3,
        "warm_request_including_freshness": stats(full),
        "freshness_only": stats(freshness),
        "peak_parent_bytes": measure(resource.RUSAGE_SELF),
        "peak_child_bytes": measure(resource.RUSAGE_CHILDREN),
    }


def processes():
    """Yield PID, parent and resident bytes, including in minimal Linux images."""
    if sys.platform == "linux":
        page = os.sysconf("SC_PAGE_SIZE")
        for path in Path("/proc").glob("[0-9]*/stat"):
            try:
                # Field 2, the process name, can contain spaces and parentheses.
                fields = path.read_bytes().rsplit(b") ", 1)[1].split()
                yield int(path.parent.name), int(fields[1]), int(fields[21]) * page
            except (OSError, ValueError, IndexError):
                continue
        return
    output = subprocess.check_output(["ps", "-A", "-o", "pid=,ppid=,rss="], text=True)
    for row in output.splitlines():
        ident, parent, size = map(int, row.split())
        yield ident, parent, size * 1024


def resident(pid):
    children = {}
    sizes = {}
    for ident, parent, size in processes():
        sizes[ident] = size
        children.setdefault(parent, []).append(ident)
    todo = [pid]
    total = 0
    while todo:
        current = todo.pop()
        total += sizes.get(current, 0)
        todo.extend(children.get(current, []))
    return total


def isolated(command, deny_network):
    if deny_network:
        return [
            "sandbox-exec",
            "-p",
            "(version 1) (allow default) (deny network*)",
            *command,
        ]
    return command


def observe(command, home, deny_network, *, cwd=None):
    """Sample outside the subject so the macOS sandbox can deny process listing."""
    command = isolated(command, deny_network)
    env = {"PATH": os.defpath, "HOME": str(home)}
    peak = 0
    with tempfile.TemporaryFile(mode="w+") as log:
        started = time.perf_counter()
        with subprocess.Popen(command, stdout=log, env=env, cwd=cwd) as proc:
            while proc.poll() is None:
                peak = max(peak, resident(proc.pid))
                try:
                    proc.wait(timeout=0.05)
                except subprocess.TimeoutExpired:
                    pass
        duration = elapsed(started)
        if proc.returncode or not peak:
            raise RuntimeError("Timing worker failed or could not be measured")
        log.seek(0)
        return log.read(), peak, round(duration, 3)


def timed_requests(call, expected, count):
    durations = []
    for index in range(3 + count):
        start = time.perf_counter()
        output = call()
        duration = elapsed(start)
        if output != expected:
            raise AssertionError("Installed transports returned different evidence")
        if index >= 3:
            durations.append(duration)
    return stats(durations)


def transports(executable, root, base, count, deny_network):
    """Reuse one warm index with a fresh CLI process or a persistent stdio server."""
    request = {"symbol": "pkg_000.pricing.discount", "task": "refactor", "budget": 1600}
    command = [executable, "context"]
    for key, value in request.items():
        command.extend(["--" + key, str(value)])
    response, peak, cold = observe(command, base, deny_network, cwd=root)
    if "caller pkg_000/checkout.py:4" not in response or "test_total" not in response:
        raise AssertionError("Unexpected evidence from the installed command")
    env = {"PATH": os.defpath, "HOME": str(base)}

    def cli_query():
        return subprocess.check_output(
            isolated(command, deny_network), cwd=root, env=env, text=True, timeout=60
        )

    cli = timed_requests(cli_query, response, count)
    server = isolated([executable.with_name("firelens-mcp")], deny_network)
    start = time.perf_counter()
    with closing(StdioClient(server, env, cwd=root)) as client:
        initialization = elapsed(start)

        def mcp_query():
            result = client.mcp(root, request)
            if result.get("isError") or "structuredContent" in result:
                raise AssertionError("Unexpected MCP response")
            (item,) = result["content"]
            return item["text"] + "\n"

        mcp = timed_requests(mcp_query, response, count)
    return {
        "first_usable_result_ms": cold,
        "sampled_peak_tree_bytes": peak,
        "warm_index_new_process": cli,
        "mcp_initialization_ms": round(initialization, 3),
        "warm_mcp_round_trip": mcp,
    }


def only_loopback_up(interfaces=Path("/sys/class/net")):
    """Check active Linux interfaces without mistaking dormant tunnels for links."""
    iff_up, iff_loopback = 0x1, 0x8
    found = False
    try:
        for device in interfaces.iterdir():
            if not device.is_dir():
                continue
            flags = int((device / "flags").read_text().strip(), 16)
            if flags & iff_up:
                if not flags & iff_loopback:
                    return False
                found = True
    except (OSError, ValueError):
        return False
    return found


def benchmark(count, deny_network, firelens=None, *, mixed=False):
    linux = sys.platform == "linux"
    loopback_start = linux and only_loopback_up()
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp).resolve()
        root = base / "source"
        identity, size = corpus(root, mixed=mixed)
        cli = None
        if firelens:
            cli = transports(firelens.resolve(), root, base, count, deny_network)
        command = [
            sys.executable,
            "-m",
            "benchmarks.performance",
            "--subject",
            str(root),
            "--samples",
            str(count),
        ]
        text, peak, _ = observe(command, base, deny_network)
        data = json.loads(text)
        cpu = platform.processor() or platform.machine()
        if sys.platform == "darwin":
            cpu = subprocess.check_output(
                ["sysctl", "-n", "machdep.cpu.brand_string"], text=True
            ).strip()
        network_disabled = deny_network
        if linux:
            data["only_loopback_up_at_start"] = loopback_start
            data["only_loopback_up_at_end"] = only_loopback_up()
            network_disabled = loopback_start and data["only_loopback_up_at_end"]
        data.update(
            network_disabled=network_disabled,
            installed_cli=cli,
            mixed_tree=mixed,
            cpu=cpu,
            corpus_sha256=identity,
            source_bytes=size,
            sampled_peak_tree_bytes=peak,
            sampling="Sum of the subject and descendant RSS, approximately every 50 ms. Shared pages may be counted twice.",
        )
        return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--deny-network",
        action="store_true",
        help="Disable networking for the timed process tree on macOS",
    )
    parser.add_argument("--samples", type=int, default=40)
    parser.add_argument(
        "--mixed",
        action="store_true",
        help="Include TypeScript, documentation, ignored files and nested ignore exceptions",
    )
    parser.add_argument(
        "--firelens",
        type=Path,
        help="Also time installed CLI processes and persistent MCP requests",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--subject", type=Path, help=argparse.SUPPRESS)
    options = parser.parse_args()
    if not 1 <= options.samples <= 1000:
        parser.error("Use 1 to 1,000 samples")
    if options.subject:
        print(
            json.dumps(
                subject(
                    options.subject, options.subject.parent / "data", options.samples
                )
            )
        )
        return
    data = benchmark(
        options.samples, options.deny_network, options.firelens, mixed=options.mixed
    )
    text = json.dumps(data, indent=2)
    if options.output:
        options.output.write_text(text + "\n")
    else:
        print(text)


if __name__ == "__main__":
    main()
