"""Conservative source overlap estimates from read-only CLI tool results."""

import re
from collections import Counter

# Grep and rg can add a path. Read, nl and FireLens can add just a number.
PREFIX = re.compile(r"^(?:.*?\.\w+[:-])?\d+(?:[:-]|\s+)\s*")


def content_text(value):
    if isinstance(value, str):
        return value
    return "\n".join(part.get("text", "") for part in value or [])


def payloads(client, events):
    """Exclude prompts, assistant text, tool discovery and failed lookups."""
    tools = {}
    for seconds, event in events:
        if client == "codex" and event["type"] == "item.completed":
            item = event["item"]
            if item.get("status") != "completed":
                continue
            if item["type"] == "command_execution":
                yield seconds, "native", item["aggregated_output"]
            elif item["type"] == "mcp_tool_call" and item["server"] == "firelens":
                result = item.get("result") or {}
                if not result.get("isError"):
                    yield seconds, "firelens", content_text(result.get("content"))
        if client == "claude" and event["type"] in ("assistant", "user"):
            parts = event["message"]["content"]
            if not isinstance(parts, list):
                continue
            for part in parts:
                if part["type"] == "tool_use":
                    tools[part["id"]] = part["name"]
                if part["type"] != "tool_result" or part.get("is_error"):
                    continue
                name = tools.get(part["tool_use_id"])
                if name == "mcp__firelens__firelens_context":
                    source = "firelens"
                elif name in ("Grep", "Read", "Glob"):
                    source = "native"
                else:
                    continue
                yield seconds, source, content_text(part.get("content"))


def unique_lines(sources):
    """Ignore boilerplate, short lines and lines shared by multiple sites."""
    counts = Counter(
        line.strip()
        for data in sources.values()
        for line in data.decode("utf-8", "replace").split("\n")
        if len(line.strip()) >= 16
    )
    return {line for line, count in counts.items() if count == 1}


def markers(sources, lines):
    result = set()
    for path, numbers in lines.items():
        text = sources[path].decode("utf-8", "replace").split("\n")
        for number in numbers:
            if not 1 <= number <= len(text):
                raise ValueError("Evidence line outside supplied source")
            result.add(text[number - 1].strip())
    return result


def measure(client, events, unique, targets):
    """Count a line once per result. A match cannot establish comprehension."""
    seen = Counter()
    by_source = {"native": set(), "firelens": set()}
    reread = set()
    native_with_overlap = 0
    native_without_new_lines = 0
    first = via = None
    eligible = targets & unique
    for seconds, source, text in payloads(client, events):
        matches = set()
        for raw in text.splitlines():
            line = raw.strip()
            if line in unique:
                matches.add(line)
            elif (trimmed := PREFIX.sub("", line, count=1).strip()) in unique:
                matches.add(trimmed)
        if source == "native" and (overlap := matches & by_source["firelens"]):
            reread.update(overlap)
            native_with_overlap += 1
            if matches == overlap:
                native_without_new_lines += 1
        seen.update(matches)
        by_source[source].update(matches)
        if first is None and matches & eligible:
            first, via = seconds, source
    return {
        "visible_lines": len(seen),
        "repeated_lines": sum(n > 1 for n in seen.values()),
        "shared_lines": len(by_source["native"] & by_source["firelens"]),
        "reread_lines": len(reread),
        "native_with_overlap": native_with_overlap,
        "native_only_previous_mcp_lines": native_without_new_lines,
        "eligible_markers": len(eligible),
        "visible_markers": len(eligible.intersection(seen)),
        "first_marker_seconds": first,
        "first_marker_source": via,
    }
