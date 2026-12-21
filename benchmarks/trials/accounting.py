"""Normalize disjoint provider counters and count each invocation exactly once."""

import hashlib
import math
from collections import Counter
from statistics import median

from app.interfaces.harnesses import CLIENTS as CLIENTS

INPUT = "input_total_including_cache"
READ = "cached_read_subset"
WRITE = "cache_write_subset"
OUTPUT = "output_total_including_reasoning"
REASONING = "reasoning_subset"
TOTAL = "total_including_subagents_once"
ESTIMATE = "estimated_firelens_payload_only"
TOKEN_FIELDS = (INPUT, READ, WRITE, OUTPUT, REASONING, TOTAL)
ARMS = "ABCDG"
COMMON = (
    "harness",
    "harness_version",
    "model_revision",
    "reasoning_effort",
    "settings_digest",
    "cache_state",
    "platform",
    "timeout_seconds",
    "token_ceiling",
    "context_limit",
)
TASK = ("task_id", "task_family", "repository", "commit", "language", "oracle")
COSTS = (
    "tool_calls",
    "firelens_calls",
    "graphify_calls",
    "index_ms",
    "elapsed_ms_including_index",
    "peak_rss_mib",
    "index_bytes",
    "stale_results",
    "unsupported_claims",
    "schema_tokens",
)


def anonymous(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:12]


def amount(value, *, integer=True):
    if value is None:
        return None
    if (
        type(value) not in (int, float)
        or (integer and type(value) != int)
        or value < 0
        or not math.isfinite(value)
    ):
        raise ValueError("Counters must be finite nonnegative numbers")
    return value


def known_sum(values):
    values = list(values)
    return sum(values) if values and None not in values else None


def normalize(call):
    """A provider-specific export must declare which counters already include subsets."""
    included = {}
    for key in (
        "input_includes_read",
        "input_includes_write",
        "output_includes_reasoning",
    ):
        if type(call.get(key)) != bool:
            raise ValueError(f"Missing counter mapping {key}")
        included[key] = call[key]
    read = amount(call.get("cached_read"))
    write = amount(call.get("cache_write"))
    reasoning = amount(call.get("reasoning"))
    inputs = known_sum(
        [
            amount(call.get("input")),
            0 if included["input_includes_read"] else read,
            0 if included["input_includes_write"] else write,
        ]
    )
    outputs = known_sum(
        [
            amount(call.get("output")),
            0 if included["output_includes_reasoning"] else reasoning,
        ]
    )
    return validate_tokens(
        {
            INPUT: inputs,
            READ: read,
            WRITE: write,
            OUTPUT: outputs,
            REASONING: reasoning,
            TOTAL: known_sum([inputs, outputs]),
        }
    )


def validate_tokens(values):
    tokens = {key: amount(values.get(key)) for key in TOKEN_FIELDS}
    if (
        tokens[INPUT] is not None
        and sum(tokens[k] or 0 for k in (READ, WRITE)) > tokens[INPUT]
    ):
        raise ValueError("Cache subsets exceed input")
    if tokens[OUTPUT] is not None and (tokens[REASONING] or 0) > tokens[OUTPUT]:
        raise ValueError("Reasoning exceeds output")
    expected = known_sum([tokens[INPUT], tokens[OUTPUT]])
    if tokens[TOTAL] is None:
        tokens[TOTAL] = expected
    elif expected is not None and tokens[TOTAL] != expected:
        raise ValueError("Provider total does not reconcile with input and output")
    elif tokens[TOTAL] < (
        tokens[INPUT] or (tokens[READ] or 0) + (tokens[WRITE] or 0)
    ) + (tokens[OUTPUT] or tokens[REASONING] or 0):
        raise ValueError("Partial counters exceed total usage")
    return tokens


def usage(calls):
    seen = {}
    for call in calls:
        identity = call.get("call_id")
        if not isinstance(identity, str) or not identity:
            raise ValueError("Every parent and child invocation needs a stable call ID")
        if call.get("aggregate"):
            raise ValueError("Export individual calls without aggregate parent totals")
        current = normalize(call)
        if identity in seen and seen[identity] != current:
            raise ValueError("Conflicting counters for one invocation")
        seen[identity] = current
    tokens = {key: known_sum(row[key] for row in seen.values()) for key in TOKEN_FIELDS}
    return tokens, set(seen)


def prepare(record):
    row = record.copy()
    if (
        row.get("schema_version") != 1
        or row.get("harness") not in CLIENTS
        or row.get("arm") not in tuple(ARMS)
    ):
        raise ValueError("Use schema 1, one supported harness and an evaluation arm")
    if any(row.get(name) in ("", None) for name in (*COMMON, *TASK, "repeat")):
        raise ValueError("Missing pinned comparison settings or task identifiers")
    if row["arm"] in "BCD" and not row.get("firelens_revision"):
        raise ValueError("Missing FireLens revision")
    if row["arm"] != "A" and not row.get("graphify_version"):
        raise ValueError("Missing Graphify version")
    for name in ("repeat", "token_ceiling", "context_limit", "timeout_seconds"):
        if amount(row[name]) == 0 and name != "repeat":
            raise ValueError("A trial needs finite time, token and context limits")
    if row.get("status") in {"timeout", "abandoned", "error"}:
        if row.get("success") is True:
            raise ValueError("A failed attempt cannot count as a success")
        row["success"] = False
    elif row.get("status") != "completed" or type(row.get("success")) != bool:
        raise ValueError("Only scored attempts and explicit failures are comparable")
    raw = row.get("tokens") or {}
    row[ESTIMATE] = amount(raw.get(ESTIMATE))
    for name in COSTS:
        row[name] = amount(
            row.get(name),
            integer=name
            not in ("index_ms", "elapsed_ms_including_index", "peak_rss_mib"),
        )
    # Count calls made by the harness. FireLens parsing a file with Graphify
    # is internal work and never counts as a separate tool invocation.
    retrieval_calls = (row["firelens_calls"] or 0) + (row["graphify_calls"] or 0)
    if row["tool_calls"] is not None and retrieval_calls > row["tool_calls"]:
        raise ValueError("Retrieval calls exceed all tool calls")
    ids = set()
    row["unique_model_calls"] = amount(row.get("unique_model_calls"))
    if row.get("usage_source") == "provider":
        tokens = validate_tokens(raw)
        if row.get("model_calls") is not None:
            counted, ids = usage(row["model_calls"])
            if any(
                tokens[k] is not None and tokens[k] != counted[k] for k in TOKEN_FIELDS
            ):
                raise ValueError("Summary conflicts with unique model calls")
            if row["unique_model_calls"] not in (len(ids), None):
                raise ValueError("Unexpected number of model calls")
            tokens = counted
            row["unique_model_calls"] = len(ids)
        if row["unique_model_calls"] is None and tokens[TOTAL] is not None:
            raise ValueError("Reconcile parent and child calls before supplying totals")
        if row["unique_model_calls"] == 0 and tokens[TOTAL]:
            raise ValueError("Usage cannot be positive without any calls")
    else:
        tokens = dict.fromkeys(TOKEN_FIELDS)
    row.update(tokens)
    row["fresh_input"] = (
        row[INPUT] - row[READ] - row[WRITE]
        if all(row[k] is not None for k in (INPUT, READ, WRITE))
        else None
    )
    return row, ids


def summarize(rows):
    successes = sum(r["success"] for r in rows)
    total = known_sum(r[TOTAL] for r in rows)
    sums = {
        key: known_sum(r[key] for r in rows)
        for key in (
            *TOKEN_FIELDS,
            "fresh_input",
            ESTIMATE,
            "unique_model_calls",
            *COSTS,
        )
    }
    for name in (
        "peak_rss_mib",
        "elapsed_ms_including_index",
        "index_ms",
        "index_bytes",
    ):
        observed = [r[name] for r in rows if r[name] is not None]
        if len(observed) != len(rows):
            sums[name] = None
        elif name == "peak_rss_mib":
            sums[name] = max(observed)
        else:
            sums[name] = median(observed)
    outcomes = Counter()
    for row in rows:
        if row["success"]:
            outcomes["passed"] += 1
        elif row["status"] == "completed":
            outcomes["failed"] += 1
        else:
            outcomes[row["status"]] += 1
    return dict(
        attempts=len(rows),
        successes=successes,
        success_rate=successes / len(rows),
        missing_usage=sum(r[TOTAL] is None for r in rows),
        tokens_per_success=total / successes
        if total is not None and successes
        else None,
        used_firelens=adoption(rows, "firelens_calls"),
        used_graphify=adoption(rows, "graphify_calls"),
        outcomes=dict(outcomes),
        **sums,
    )


def adoption(rows, field):
    """Count attempts with a direct call, preserving missing observations."""
    if any(row[field] is None for row in rows):
        return None
    return sum(row[field] > 0 for row in rows)
