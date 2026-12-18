"""Compare matched trials and resample whole tasks with repeats kept together."""

import random
from collections import defaultdict
from statistics import mean, median

from benchmarks.trials.accounting import (
    COMMON,
    TASK,
    TOTAL,
    anonymous,
    known_sum,
    prepare,
    summarize,
)


def ratios(pairs):
    left, right = zip(*pairs, strict=True)
    base_pass = sum(r["success"] for r in left)
    new_pass = sum(r["success"] for r in right)
    base_tokens = known_sum(r[TOTAL] for r in left)
    new_tokens = known_sum(r[TOTAL] for r in right)
    saving = None
    if base_pass and new_pass and base_tokens and new_tokens is not None:
        saving = 1 - (new_tokens / new_pass) / (base_tokens / base_pass)
    joint = [
        b[TOTAL] - a[TOTAL] if None not in (a[TOTAL], b[TOTAL]) else None
        for a, b in pairs
        if a["success"] and b["success"]
    ]
    return {
        "pass_rate_difference": (new_pass - base_pass) / len(pairs),
        "relative_saving": saving,
        "joint_success_mean_token_difference": mean(joint)
        if joint and None not in joint
        else None,
    }


def intervals(groups, draws, seed):
    """Percentile 95% intervals. Never drop undefined draws to get a bound."""
    fields = (
        "pass_rate_difference",
        "relative_saving",
        "joint_success_mean_token_difference",
    )
    if len(groups) < 2 or draws < 1:
        return dict.fromkeys(fields)
    rng = random.Random(seed)
    samples = {field: [] for field in fields}
    for _ in range(draws):
        chosen = rng.choices(groups, k=len(groups))
        values = ratios([pair for group in chosen for pair in group])
        for field in fields:
            samples[field].append(values[field])
    result = {}
    for field, values in samples.items():
        if None in values:
            result[field] = None
        else:
            values.sort()
            result[field] = [
                values[round((draws - 1) * fraction)] for fraction in (0.025, 0.975)
            ]
    return result


def compare(baseline, candidate, *, draws, seed):
    left = {(r["task_id"], r["repeat"]): r for r in baseline}
    right = {(r["task_id"], r["repeat"]): r for r in candidate}
    if left.keys() != right.keys():
        return {"paired": False, "unmatched": len(left.keys() ^ right.keys())}
    groups = defaultdict(list)
    regressions = []
    for key in sorted(left):
        a, b = left[key], right[key]
        if a["success"] and not b["success"]:
            regressions.append({"task": anonymous(a["task_id"]), "repeat": a["repeat"]})
        groups[key[0]].append((a, b))
    pairs = [pair for group in groups.values() for pair in group]
    controls = [(a, b) for a, b in pairs if a["task_family"] == "one-file"]
    overhead = None
    if controls and all(a[TOTAL] and b[TOTAL] is not None for a, b in controls):
        overhead = median(b[TOTAL] / a[TOTAL] - 1 for a, b in controls)
    return {
        "paired": True,
        "tasks": len(groups),
        "pairs": len(pairs),
        "joint_successes": sum(a["success"] and b["success"] for a, b in pairs),
        "new_failures": regressions,
        "one_file_median_overhead": overhead,
        **ratios(pairs),
        "ci95": intervals(list(groups.values()), draws, seed),
    }


def compare_group(rows, draws, seed):
    by_arm = defaultdict(list)
    for r in rows:
        by_arm[r["arm"]].append(r)
    comparisons = {}
    for a, b in ("AB", "AC", "AD", "AG", "GC", "GD", "BC", "CD"):
        if a in by_arm and b in by_arm:
            comparisons[f"{b} vs {a}"] = compare(
                by_arm[a], by_arm[b], draws=draws, seed=seed
            )
    return {
        "arms": {k: summarize(v) for k, v in sorted(by_arm.items())},
        "comparisons": comparisons,
    }


def evaluate(records, *, draws=5000, seed=701):
    rows = []
    seen = set()
    identifiers = set()
    tasks = {}
    versions = defaultdict(set)
    for record in records:
        row, calls = prepare(record)
        if rows and any(row[k] != rows[0][k] for k in COMMON):
            raise ValueError(
                "Keep different harnesses, models, settings, limits and caches in separate strata"
            )
        if seen.intersection(calls):
            raise ValueError("One model invocation appears in multiple attempts")
        seen.update(calls)
        identity = (row["task_id"], row["repeat"], row["arm"])
        if identity in identifiers:
            raise ValueError("Duplicate attempt")
        identifiers.add(identity)
        settings = tuple(row[k] for k in TASK)
        if tasks.setdefault(row["task_id"], settings) != settings:
            raise ValueError("Task, oracle or repository revision changed across runs")
        for key in ("firelens_revision", "graphify_version"):
            if row.get(key):
                versions[key].add(row[key])
                if len(versions[key]) > 1:
                    raise ValueError(f"Inconsistent {key}")
        rows.append(row)
    if not rows:
        raise ValueError("Supply a nonempty JSONL file of scored attempts")
    repositories = defaultdict(list)
    families = defaultdict(list)
    for row in rows:
        repositories[anonymous(row["repository"])].append(row)
        families[anonymous(row["task_family"])].append(row)
    subgroups = {}
    for key, groups in (("repositories", repositories), ("families", families)):
        subgroups[key] = {
            alias: compare_group(group, 0, seed)
            for alias, group in sorted(groups.items())
        }
    return {
        "harness": rows[0]["harness"],
        "stratum": anonymous([rows[0][k] for k in COMMON]),
        "distinct_tasks": len(tasks),
        "bootstrap_draws": draws,
        "bootstrap_seed": seed,
        **compare_group(rows, draws, seed),
        **subgroups,
    }
