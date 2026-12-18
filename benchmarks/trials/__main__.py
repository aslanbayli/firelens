"""Plan or summarize provider trials locally. Does not run any harness."""

import argparse
import json
from pathlib import Path

from benchmarks.trials.paired import evaluate
from benchmarks.trials.pilot import manifest, prepare
from benchmarks.trials.plan import schedule, verify_plan
from benchmarks.trials.report import render


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    plan = sub.add_parser("plan", help="Randomize a pinned task manifest")
    plan.add_argument("spec", type=Path)
    plan.add_argument(
        "--pilot", action="store_true", help="Use the 12 pinned development tasks"
    )
    plan.add_argument("--repeats", type=int, default=3)
    plan.add_argument("--seed", type=int, default=7897)
    plan.add_argument("--output", type=Path, required=True)
    project = sub.add_parser(
        "prepare", help="Write one fresh source-only pilot worktree"
    )
    project.add_argument("task", choices=[row["task_id"] for row in manifest()])
    project.add_argument("directory", type=Path)
    project.add_argument("--public-cache", type=Path)
    report = sub.add_parser("report", help="Summarize scored provider records")
    report.add_argument("records", type=Path)
    report.add_argument(
        "--plan", type=Path, help="Check every planned attempt and pinned setting"
    )
    report.add_argument("--output", type=Path, required=True)
    report.add_argument(
        "--html", type=Path, help="Also create a standalone offline comparison"
    )
    args = parser.parse_args()
    if args.action == "prepare":
        print(prepare(args.task, args.directory, args.public_cache))
    elif args.action == "plan":
        spec = json.loads(args.spec.read_text())
        if args.pilot:
            if "tasks" in spec or spec.get("split", "pilot") != "pilot":
                parser.error("Use --pilot with pilot settings and no custom tasks")
            spec["tasks"] = manifest()
        records = schedule(spec, args.repeats, args.seed)
        with args.output.open("x") as stream:
            for row in records:
                print(json.dumps(row, separators=(",", ":")), file=stream)
    else:
        with args.records.open() as stream:
            rows = [json.loads(line) for line in stream if line.strip()]
        if args.plan:
            with args.plan.open() as stream:
                planned = [json.loads(line) for line in stream if line.strip()]
            verify_plan(planned, rows)
        report = evaluate(rows)
        report["plan_verified"] = bool(args.plan)
        with args.output.open("x") as stream:
            print(json.dumps(report, indent=2, allow_nan=False), file=stream)
        if args.html:
            with args.html.open("x") as stream:
                print(render(report), file=stream)


if __name__ == "__main__":
    main()
