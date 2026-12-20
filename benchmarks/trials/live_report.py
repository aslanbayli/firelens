"""Validate read-only client runs and compare scored pairs using CLI usage totals."""

import argparse
import json
import statistics
from pathlib import Path

from benchmarks.trials.accounting import TOTAL, known_sum
from benchmarks.trials.paired import compare


def scored(directory, grades):
    """One manual grade per trial, including failures. Do not export source or answers."""
    plan = json.loads((directory / "plan.json").read_text())
    rows = [
        json.loads(line)
        for line in (directory / "attempts.jsonl").read_text().splitlines()
    ]
    if len(rows) != len(plan["plan"]) or len(grades) != len(rows):
        raise ValueError(
            "Expected one recorded outcome and one grade per planned attempt"
        )
    result = []
    for i, (row, expected, grade) in enumerate(
        zip(rows, plan["plan"], grades, strict=True)
    ):
        if row["trial"] != i or any(row[k] != v for k, v in expected.items()):
            raise ValueError(f"Attempt {i} differs from plan")
        if grade not in ("pass", "alternative", "fail"):
            raise ValueError(f"Unknown grade on trial {i}")
        if row["status"] != "completed" and grade != "fail":
            raise ValueError(f"Unfinished trial {i} cannot earn a pass")
        if row["arm"] == "native" and row["mcp_calls"]:
            raise ValueError("MCP was used in the native arm")
        result.append({**row, "client": plan["client"], "grade": grade})
    return result


def summary(rows, *, strict=False):
    if len({r["client"] for r in rows}) != 1 or not any(
        r["arm"] == "native" for r in rows
    ):
        raise ValueError("Compare one client at a time with a native baseline")
    groups = {}
    for row in rows:
        if (
            row.get("total") is not None
            and row["total"] != row["input"] + row["output"]
        ):
            raise ValueError("Inconsistent client usage")
        groups.setdefault(row["arm"], []).append(
            {
                **row,
                "task_id": row["id"],
                "task_family": "one-file" if row["id"] == "file-limit" else "other",
                "success": row["grade"] == "pass"
                or (not strict and row["grade"] == "alternative"),
                TOTAL: row.get("total"),
            }
        )
    arms = {}
    comparisons = {}
    for name, group in groups.items():
        keys = {(r["id"], r["repeat"]) for r in group}
        if len(keys) != len(group):
            raise ValueError("Repeated attempt")
        answers = sum(r["success"] for r in group)
        tokens = known_sum(r[TOTAL] for r in group)
        arms[name] = {
            "attempts": len(group),
            "passed": answers,
            "using_mcp": sum(r["mcp_successes"] > 0 for r in group),
            "total_tokens": tokens,
            "tokens_per_pass": tokens / answers
            if answers and tokens is not None
            else None,
            "total_seconds": sum(r["seconds"] for r in group),
            "median_seconds": statistics.median(r["seconds"] for r in group),
            "tool_turns": sum(r["tool_turns"] for r in group),
            "native_calls": sum(r["native_calls"] for r in group),
            "mcp_calls": sum(r["mcp_calls"] for r in group),
        }
        if name != "native":
            pair = compare(groups["native"], group, draws=5000, seed=701)
            if not pair["paired"]:
                raise ValueError(f"Missing paired attempts in {name}")
            comparisons[name] = pair
    return {"arms": arms, "vs_native": comparisons}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "grades",
        type=Path,
        help="One of pass, alternative, fail per line, in trial order",
    )
    args = parser.parse_args()
    rows = scored(args.directory, args.grades.read_text().splitlines())
    reports = {"task": summary(rows), "strict": summary(rows, strict=True)}
    print(json.dumps(reports, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
