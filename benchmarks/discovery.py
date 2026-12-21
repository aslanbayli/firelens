"""Score first-response evidence through the real compact MCP transport."""

import argparse
import json
import tempfile
from pathlib import Path

from benchmarks.fixtures.discovery import CASES, create
from benchmarks.stdio import trial_client
from benchmarks.tokenizer import Meter


def evaluate(client, root, meter):
    results = []
    for name, (request, required, excluded) in CASES.items():
        response = client.mcp(root, request)
        if response.get("isError"):
            raise ValueError(f"MCP error on {name}")
        (block,) = response["content"]
        text = block["text"]
        missing = [s for s in required if s not in text]
        unexpected = [s for s in excluded if s in text]
        results.append(
            {
                "case": name,
                "success": not missing and not unexpected,
                "missing": missing,
                "unexpected": unexpected,
                "tokens": meter.count(text),
            }
        )
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tokenizer", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, Meter(args.tokenizer) as meter:
        base = Path(tmp).resolve()
        root = create(base / "repo")
        with trial_client("C", root, base) as client:
            results = evaluate(client, root, meter)
    print(json.dumps(results, indent=2))
    if not all(r["success"] for r in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
