"""Read a historical probe CSV without importing either version of FireLens."""

import argparse
import csv
from collections import defaultdict
from pathlib import Path


def summarize(path: Path, depth: int, limit: int = 3) -> dict[str, int]:
    proposals = defaultdict(list)
    observed = set()
    with path.open(encoding="utf-8", newline="") as data:
        for row in csv.DictReader(data):
            key = (row["symbol"], row["test"])
            if int(row["observed"]):
                observed.add(key)
            hops = int(row["min_graph_hops_up_to_5"] or 9)
            if int(row["literal"]) or hops <= depth:
                proposals[key[0]].append((hops if hops <= depth else 9, key[1]))
    chosen = {
        (symbol, test)
        for symbol, options in proposals.items()
        for _, test in sorted(options)[:limit]
    }
    return {
        "symbols": len({s for s, _ in observed}),
        "observed": len(observed),
        "suggestions": len(chosen),
        "hits": len({s for s, _ in chosen & observed}),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    args = parser.parse_args()
    for depth in range(6):
        print(depth, summarize(args.csv, depth))
