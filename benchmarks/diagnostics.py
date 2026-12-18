"""Scripted fixture replays. No agent, model-call usage, or inferred task success."""

import argparse
import asyncio
import contextlib
import io
import json
import random
import tempfile
import time
from collections import Counter
from pathlib import Path

from app.core.config import Settings
from app.core.context import ContextRequest, estimate
from app.core.runtime import build_runtime
from app.indexing.snapshot import Limits, scan
from app.interfaces.mcp_server import create_mcp_server
from benchmarks.fixtures.languages import EXAMPLES
from benchmarks.fixtures.repository import SCENARIOS, create, git, mutate
from benchmarks.stdio import trial_client
from benchmarks.tokenizer import Meter

BUDGET = 800
TASKS = (
    "one-file",
    "ambiguity",
    "indirect-test",
    "frame",
    "receiver",
    "typescript-reexport",
    "oversized",
    "staged",
    "deleted",
    "negative",
    "delta",
    "new-edge",
    "compaction",
    "detail-upgrade",
    "long-session",
)

LONG_SOURCE = '''def discount(total, items=(), *, member=False, coupon=None):
    """Calculate a checkout price in cents."""
    if not isinstance(total, int) or total < 0:
        raise ValueError("expected a non-negative integer total")
    if total == 0:
        return 0

    eligible = 0
    for item in items:
        if item["category"] in {"gift_card", "postage"}:
            continue
        price = item["unit_price"] * item["quantity"]
        if price < 0:
            raise ValueError("invalid item cost")
        eligible += price
    if not items:
        eligible = total

    maximum = min(total, eligible) // 2
    saving = 5
    if member:
        saving += eligible // 10
    if coupon:
        if coupon["minimum"] > total:
            raise ValueError("minimum purchase not met")
        saving += coupon["credit"]

    return total - min(maximum, saving)
'''


def scenario(name):
    if name == "long-session":
        args = {
            "symbol": "pricing.discount",
            "task": "refactor",
            "detail": "implementation",
        }

        def repeat(key):
            return {
                "request": {**args, "delta_from": "$receipt." + key},
                "save": key + "1",
            }

        return {
            "fixture": "python",
            "steps": [
                {"write": {"pricing.py": LONG_SOURCE}},
                {"request": args, "save": "A"},
                repeat("A"),
                {
                    "write": {
                        "cart.py": "from pricing import discount\ndef cart(total):\n    return discount(total)\n"
                    }
                },
                repeat("A1"),
                {
                    "write": {
                        "pricing.py": LONG_SOURCE.replace("saving = 5", "saving = 8")
                    }
                },
                repeat("A11"),
                repeat("A111"),
                {
                    "request": {
                        "ref": "$ref.A1111",
                        "detail": "implementation",
                        "delta_from": "$receipt.A1111",
                    }
                },
                {"request": args},
            ],
        }
    if name == "one-file":
        return {
            "fixture": "python",
            "steps": [{"request": {"symbol": "pricing.discount"}}],
        }
    if name == "frame":
        return {
            "fixture": "python",
            "steps": [{"request": {"at": "checkout.py:4", "task": "debug"}}],
        }
    return SCENARIOS[name]


def oracle(task, turn):
    if task == "long-session":
        expected = ["pricing.py"]
        if turn in {0, 3, 5, 6}:
            expected.extend(
                ["saving = 5" if turn == 0 else "saving = 8", "return total - min"]
            )
        if turn == 2:
            expected.extend(["cart.py", "return discount(total)"])
        return expected, ["saving = 5"] if turn >= 3 else []
    checks = {
        "one-file": (["pricing.py", "discount"], []),
        "ambiguity": (["pricing.py", "display.py"], []),
        "indirect-test": (
            ["pricing.py", "checkout.py", "tests/test_checkout.py"],
            ["display.discount"],
        ),
        "frame": (["pricing.py", "checkout.py", "discount"], []),
        "receiver": (["services.py", "runtime.py:8"], ["Other.index_repository"]),
        "typescript-reexport": (["src/price.ts", "src/cart.ts"], ["src/other.ts"]),
        "oversized": (["big.py", "Big"], []),
        "staged": (
            ["pricing.py", "total - 5", f"total - {4 if turn == 0 else 3}"],
            [f"total - {3 if turn == 0 else 4}"],
        ),
        "deleted": (["pricing.py", "discount", "checkout.py"], []),
        "negative": ([], []),
        "delta": (
            ["pricing.py"]
            + ([] if turn == 1 else [f"total - {4 if turn == 3 else 5}"]),
            ["total - 5"] if turn == 3 else [],
        ),
        "new-edge": (["pricing.py", "checkout.py"] + (["cart.py"] if turn else []), []),
        "compaction": (["return total - 5"], []),
        "detail-upgrade": (["return total - 5"], [])
        if turn
        else (["discount"], ["return total - 5"]),
    }
    return checks[task]


def native(root, args):
    if diff := args.get("diff"):
        return git(
            root,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--cached" if diff == "staged" else "HEAD",
            "--",
        )
    data = scan(root, Limits()).sources
    if "ref" in args or (
        args.get("symbol") == "pricing.discount"
        and args.get("detail") == "implementation"
    ):
        return "pricing.py:1\n" + data["pricing.py"].decode()
    if "at" in args:
        path, line = args["at"].split(":")
        return args["at"] + " " + data[path].decode().splitlines()[int(line) - 1]
    term = args["symbol"].rsplit(".", 1)[-1]
    return "\n".join(
        f"{path}:{line} {text}"
        for path, source in data.items()
        for line, text in enumerate(source.decode().splitlines(), 1)
        if term in text
    )


def graphify(root, args):
    from graphify.build import build_from_json
    from graphify.extract import extract
    from graphify.serve import _query_graph_text

    if "diff" in args or "ref" in args or "at" in args:
        return native(root, args)
    with (
        tempfile.TemporaryDirectory() as temp,
        contextlib.chdir(root),
        contextlib.redirect_stdout(io.StringIO()),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        paths = [root / p for p in scan(root, Limits()).sources]
        raw = extract(paths, root=root, cache_root=Path(temp), parallel=False)
        graph = build_from_json(raw, directed=True, root=root)
        term = args["symbol"].rsplit(".", 1)[-1]
        return _query_graph_text(
            graph, term, depth=2, token_budget=args["budget"], seed_root=root
        )


def replay(task, arm, repeat, meter):
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp).resolve()
        case = scenario(task)
        root = create(base / "checkout", case["fixture"])
        runtime = build_runtime(
            Settings(allowed_roots=[root], data_dir=base / "cache", reuse=arm == "D")
        )
        saved = {}
        requests = []
        for step in case["steps"]:
            if "request" not in step:
                mutate(root, step)
                continue
            args = {"budget": BUDGET, **step["request"]}
            turn = len(requests)
            start = time.perf_counter()
            status = ""
            if arm == "A" or (arm == "B" and "diff" in args):
                text = native(root, args)
            elif arm == "G":
                text = graphify(root, args)
            else:
                if arm == "B":
                    args.update(
                        task="locate",
                        include=["definition", "callers"]
                        if "ref" not in args
                        else ["definition"],
                    )
                if "delta_from" in args:
                    key = args.pop("delta_from").split(".")[1]
                    if arm == "D":
                        if not saved[key].receipt:
                            raise AssertionError("No receipt issued with reuse enabled")
                        args["delta_from"] = saved[key].receipt
                if "ref" in args:
                    key = args["ref"].split(".")[1]
                    args["ref"] = saved[key].items[0]["ref"]
                result = runtime.context(ContextRequest(**args))
                if step.get("save"):
                    saved[step["save"]] = result
                text = result.render()
                status = result.status
            elapsed = round(1000 * (time.perf_counter() - start), 2)
            visible, tokens = meter.pack(text + "\n", args["budget"])
            expected, forbidden = oracle(task, turn)
            covered = all(key in visible for key in expected) and not any(
                key in visible for key in forbidden
            )
            if task == "negative":
                covered = (
                    not text.strip()
                    or status == "no_match"
                    or text.lower().startswith(("no match", "no node"))
                )
            requests.append(
                {
                    "bytes": len(visible.encode()),
                    "payload_tokens": tokens,
                    "estimated_tokens": estimate(visible),
                    "contains_expected_evidence": covered,
                    "elapsed_ms": elapsed,
                    "status": status or None,
                }
            )
        return {"task": task, "arm": arm, "repeat": repeat, "requests": requests}


def calibration(meter):
    rows = {case.format: case.source for case in EXAMPLES}
    rows["unicode"] = "变量长度 = измерение + λ + κόστος  # 💡\n" * 16
    rows["long_identifier"] = (
        "def " + ("long_identifier0123456789_" * 40) + "(value): return value"
    )
    results = {}
    for label, text in rows.items():
        results[label] = {
            "bytes": len(text.encode()),
            "estimated": estimate(text),
            "tokens": meter.count(text),
        }
    return results


def discovery(meter, arms):
    """Measure the available tool descriptions even when no tool gets called."""
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        root = base / "project"
        root.mkdir()
        for arm in arms:
            tools, instructions = [], ""
            if arm != "A":
                with trial_client(arm, root, base) as client:
                    instructions = client.initialized.get("instructions", "")
                    tools = client.rpc("tools/list", {})["tools"]
            schema = json.dumps(tools, separators=(",", ":")) if tools else ""
            results[arm] = {
                "tools": [tool["name"] for tool in tools],
                "tools_tokens": meter.count(schema),
                "instructions_tokens": meter.count(instructions),
            }
    return results


def run(meter, arms, repeats):
    schema = asyncio.run(create_mcp_server().list_tools())
    rendering = json.dumps(
        [
            tool.model_dump(by_alias=True, exclude_none=True, mode="json")
            for tool in schema
        ],
        separators=(",", ":"),
    )
    randomizer = random.Random(7897)
    records = []
    for repeat in range(repeats):
        for name in TASKS:
            for arm in randomizer.sample(list(arms), len(arms)):
                records.append(replay(name, arm, repeat, meter))
    summary = {}
    for arm in arms:
        rows = [row for row in records if row["arm"] == arm]
        missing = Counter(
            r["task"]
            for r in rows
            if not all(q["contains_expected_evidence"] for q in r["requests"])
        )
        summary[arm] = {
            "scenarios": len(rows),
            "with_all_expected_evidence": len(rows) - sum(missing.values()),
            "missing": dict(sorted(missing.items())),
            "payload_tokens": sum(
                q["payload_tokens"] for r in rows for q in r["requests"]
            ),
        }
    return {
        "scope": "Forced offline retrieval only. No model, task success, adoption, billing or provider usage.",
        "encoding": "o200k_base via js-tiktoken 1.0.21",
        "repeats": repeats,
        "schema_tokens": meter.count(rendering),
        "extra_mcp_discovery": discovery(meter, arms),
        "calibration": calibration(meter),
        "summary": summary,
        "records": records,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--meter", type=Path, required=True)
    parser.add_argument("--arms", default="ABCG")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.arms or set(args.arms) - set("ABCDG") or not 1 <= args.repeats <= 20:
        parser.error("Choose arms A, B, C, D, G and 1 to 20 repeats")
    with Meter(args.meter) as meter:
        report = run(meter, args.arms, args.repeats)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
