"""Plan or summarize provider trials locally. Does not run any harness."""

import argparse
import json
from pathlib import Path

from benchmarks.trials.paired import evaluate
from benchmarks.trials.plan import schedule
from benchmarks.trials.report import render


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    plan = sub.add_parser("plan", help="Randomize a pinned task manifest")
    plan.add_argument("spec", type=Path)
    plan.add_argument("--repeats", type=int, default=3)
    plan.add_argument("--seed", type=int, default=7897)
    plan.add_argument("--output", type=Path, required=True)
    report = sub.add_parser("report", help="Summarize scored provider records")
    report.add_argument("records", type=Path)
    report.add_argument("--output", type=Path, required=True)
    report.add_argument(
        "--html", type=Path, help="Also create a standalone offline comparison"
    )
    args = parser.parse_args()
    if args.action == "plan":
        records = schedule(json.loads(args.spec.read_text()), args.repeats, args.seed)
        with args.output.open("x") as stream:
            for row in records:
                print(json.dumps(row, separators=(",", ":")), file=stream)
    else:
        with args.records.open() as stream:
            report = evaluate(json.loads(line) for line in stream if line.strip())
        with args.output.open("x") as stream:
            print(json.dumps(report, indent=2, allow_nan=False), file=stream)
        if args.html:
            with args.html.open("x") as stream:
                print(render(report), file=stream)


if __name__ == "__main__":
    main()
