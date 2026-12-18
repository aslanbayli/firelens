"""Generate a randomized schedule only. No harness or provider is launched."""

import json
import random
from pathlib import Path

from benchmarks.trials.accounting import ARMS, CLIENTS, COMMON, TASK, amount

TEMPLATE = Path(__file__).resolve().parents[1] / "fixtures/run-record.json"


def schedule(spec, repeats=3, seed=7897):
    common = {
        key: spec.get(key) for key in (*COMMON, "firelens_revision", "graphify_version")
    }
    if common["harness"] not in CLIENTS or any(
        value is None or value == "" for value in common.values()
    ):
        raise ValueError(
            "Pin the harness, settings, model, platform, limits, and tool revisions"
        )
    for key in ("timeout_seconds", "token_ceiling", "context_limit"):
        if not amount(common[key]):
            raise ValueError("Set positive time, usage and context limits")
    if not 1 <= repeats <= 100:
        raise ValueError("Choose 1 to 100 repeats")
    arms = spec.get("arms", ARMS)
    if len(set(arms)) != len(arms) or len(arms) < 2 or set(arms) - set(ARMS):
        raise ValueError("Choose at least two distinct supported arms")
    tasks = spec.get("tasks", [])
    if not tasks or len({r["task_id"] for r in tasks}) != len(tasks):
        raise ValueError("Supply distinct tasks")
    holdouts = set(spec.get("holdout_repositories", []))
    if spec.get("split", "pilot") not in ("pilot", "holdout"):
        raise ValueError("Choose pilot or holdout")
    for task in tasks:
        if not all(task.get(k) for k in TASK):
            raise ValueError("Each task needs a revision and a predeclared oracle")
        if (task["repository"] in holdouts) != (spec.get("split") == "holdout"):
            raise ValueError(
                "Keep entire repositories separate between pilot and holdout"
            )
    template = json.loads(TEMPLATE.read_text())
    order = random.Random(seed)
    result = []
    for repeat in range(repeats):
        for task in order.sample(tasks, len(tasks)):
            for arm in order.sample(list(arms), len(arms)):
                record = {
                    **template,
                    **common,
                    **{k: task[k] for k in TASK},
                    "arm": arm,
                    "repeat": repeat,
                    "status": "planned",
                }
                result.append(record)
    return result
